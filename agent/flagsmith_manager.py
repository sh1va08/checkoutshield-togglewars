"""CheckoutShield: human-gated Flagsmith incident policy management (stdlib only)."""
from __future__ import annotations
import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit, urljoin
from urllib.request import Request, build_opener, HTTPRedirectHandler

BASE = 'https://api.flagsmith.com/api/v1/'
ROOT = Path(__file__).resolve().parents[1]
THRESHOLD = 'otp_trigger_amount'
GUARD = 'strict_velocity_check'

class ManagerError(Exception):
    pass

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

class AdminAPI:
    def __init__(self, key):
        if not isinstance(key, str) or not key or any(c.isspace() for c in key):
            raise ManagerError('Missing or invalid FLAGSMITH_ORG_KEY')
        self._key = key
        self._opener = build_opener(NoRedirect())

    def request(self, method, path, payload=None):
        url = urljoin(BASE, path)
        parsed = urlsplit(url)
        if (parsed.scheme, parsed.netloc) != ('https', 'api.flagsmith.com') or not parsed.path.startswith('/api/v1/'):
            raise ManagerError('Refused unexpected API destination')
        req = Request(url, method=method, headers={'Authorization': 'Api-Key '+self._key,
                      'Accept':'application/json','Content-Type':'application/json'},
                      data=None if payload is None else json.dumps(payload).encode())
        try:
            with self._opener.open(req, timeout=10) as response:
                raw = response.read(2_000_001)
                if len(raw)>2_000_000:
                    raise ManagerError('API response exceeds size limit')
                return json.loads(raw) if raw else None
        except HTTPError as exc:
            hint = {400:'invalid request or incompatible feature versioning',401:'check organisation key',403:'check permissions/change requests',404:'check environment/feature state',429:'rate limited; stop and retry manually'}.get(exc.code,'server or transport error')
            raise ManagerError(f'{method} HTTP {exc.code}: {hint}') from None
        except (URLError, TimeoutError, OSError, ValueError):
            raise ManagerError(f'{method} network/response failure; write outcome may be unknown') from None

@dataclass(frozen=True)
class Policy:
    otp_threshold: int
    velocity_guard: bool

@dataclass(frozen=True)
class Snapshot:
    policy: Policy
    threshold_id: int
    guard_id: int
    threshold_wire_type: str
    versioned: bool
    project_id: int | None

@dataclass(frozen=True)
class RiskReport:
    incident_id: str
    affected_orders: int
    exposure_cents: int
    mode: str = 'incident'
    run_id: str = 'incident-demo'

    @classmethod
    def parse(cls, report):
        if not isinstance(report, dict):
            raise ManagerError('Risk report must be an object')
        try:
            r = cls(**{k: report[k] for k in ('incident_id','affected_orders','exposure_cents','mode','run_id')})
        except (KeyError, TypeError):
            raise ManagerError('Risk report missing required fields') from None
        if r.mode != 'incident' or any(not isinstance(s,str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}',s) for s in (r.incident_id,r.run_id)):
            raise ManagerError('Invalid incident scope or identifier')
        if type(r.affected_orders) is not int or not 5<=r.affected_orders<=100000 or type(r.exposure_cents) is not int or not 0<r.exposure_cents<=10**12:
            raise ManagerError('Risk report has invalid counts/exposure')
        return r

def format_report(report, current, recommended):
    """Render Dan 1 evidence and live policy; no API writes or authorization."""
    r = RiskReport.parse(report)
    money = lambda cents: f"${Decimal(cents) / 100:,.2f}"
    lines = [
        f'Current Policy: OTP ${current.otp_threshold} | Velocity {"ON" if current.velocity_guard else "OFF"}',
        f'Threat Detected: {r.affected_orders} suspicious synthetic approvals; '
        f'observed exposure {money(r.exposure_cents)} (not actual loss).',
    ]
    # Ranges are optional for backward compatibility with older reports.
    # Render them only when the cluster evidence reconciles to the summary.
    clusters = report.get('clusters')
    if isinstance(clusters, list) and clusters and all(isinstance(c, dict) for c in clusters):
        valid = []
        for c in clusters:
            keys = ('min_amount_cents', 'max_amount_cents', 'affected_orders', 'exposure_cents', 'otp_threshold_cents')
            if any(type(c.get(k)) is not int for k in keys):
                break
            lo, hi, count, exposure, threshold = (c[k] for k in keys)
            if not (0 < lo <= hi < threshold and count >= 5 and lo * count <= exposure <= hi * count):
                break
            valid.append((lo, hi, count, exposure, threshold))
        if (len(valid) == len(clusters) and sum(c[2] for c in valid) == r.affected_orders
                and sum(c[3] for c in valid) == r.exposure_cents):
            for lo, hi, count, exposure, threshold in valid:
                lines.append(f'Observed cluster: {count} approvals | {money(lo)}–{money(hi)} | '
                             f'{money(exposure)} exposure | historical OTP cutoff {money(threshold)}')
    lines.append(f'Recommended Policy: OTP ${recommended.otp_threshold} | '
                 f'Velocity {"ON" if recommended.velocity_guard else "OFF"}')
    return '\n'.join(lines)

class Audit:
    def __init__(self, path):
        self.path = Path(path)
    def record(self, event, **fields):
        row = {'timestamp':datetime.now(timezone.utc).isoformat(),'event':event,**fields}
        try:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            with self.path.open('a',encoding='utf-8') as f:
                f.write(json.dumps(row,sort_keys=True)+'\n'); f.flush(); os.fsync(f.fileno())
        except OSError:
            raise ManagerError('Audit log unavailable; stop and inspect manually') from None

class FlagsmithManager:
    def __init__(self, api, env_key, audit, experiment_key=None, *, shared=False, environment_name=None, project_id=None, experiment_closed=False):
        if not isinstance(env_key,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',env_key):
            raise ManagerError('Set a valid FLAGSMITH_INCIDENT_ENV_KEY')
        if shared:
            if experiment_key and experiment_key != env_key:
                raise ManagerError('Shared mode requires identical environment keys')
            if not isinstance(environment_name,str) or not environment_name.strip() or len(environment_name)>100 or any(ord(c)<32 for c in environment_name):
                raise ManagerError('Shared mode requires the exact sandbox environment name')
            if type(project_id) is not int or project_id<=0:
                raise ManagerError('Shared mode requires a numeric sandbox project ID')
        elif experiment_key and experiment_key == env_key:
            raise ManagerError('Incident key must differ from Experiment key unless shared mode explicitly selected')
        self.shared = shared
        self.environment_name = environment_name if shared else 'Incident'
        self.project_id = project_id if shared else None
        self.experiment_closed = experiment_closed is True
        self.api, self.audit = api,audit
        self._env_key = env_key
        self.env_path = f'environments/{env_key}/'
        self.states_path = self.env_path+'featurestates/'

    def _scope(self):
        env = self.api.request('GET',self.env_path)
        if not isinstance(env,dict) or env.get('name') != self.environment_name:
            raise ManagerError('Refused: unexpected environment name')
        if self.shared and env.get('project') != self.project_id:
            raise ManagerError('Refused: unexpected sandbox project ID')
        if type(env.get('use_v2_feature_versioning')) is not bool:
            raise ManagerError('Cannot determine feature versioning mode')
        if env['use_v2_feature_versioning'] and (type(env.get('project')) is not int or env['project'] <= 0):
            raise ManagerError('Versioned environment requires a verified numeric project ID')
        if env.get('minimum_change_request_approvals',0) != 0:
            raise ManagerError('Environment requires change requests; direct writes refused')
        return env

    def _rows(self,path):
        rows=[]; seen=set()
        for _ in range(20):
            if path in seen: raise ManagerError('API pagination loop')
            seen.add(path)
            data=self.api.request('GET',path)
            if isinstance(data,list): return rows+data
            if not isinstance(data,dict) or not isinstance(data.get('results'),list):
                raise ManagerError('Invalid feature states response')
            rows.extend(data['results']); nxt=data.get('next')
            if not nxt: return rows
            if not isinstance(nxt,str): raise ManagerError('Invalid pagination link')
            resolved=urlsplit(urljoin(BASE,nxt))
            expected=urlsplit(urljoin(BASE,self.states_path))
            if (resolved.scheme,resolved.netloc,resolved.path)!=(expected.scheme,expected.netloc,expected.path):
                raise ManagerError('Unexpected pagination destination')
            path=nxt
        raise ManagerError('Pagination limit exceeded')

    def _state(self,name):
        # Server filters by feature_name; also check returned name when included.
        rows=self._rows(self.states_path+'?'+urlencode({'feature_name':name}))
        candidates=[]
        for row in rows:
            if not isinstance(row,dict): raise ManagerError('Malformed feature state')
            if row.get('identity') is not None or row.get('feature_segment') is not None: continue
            feature=row.get('feature')
            actual=feature.get('name') if isinstance(feature,dict) else row.get('feature_name')
            if actual is not None and actual!=name: continue
            candidates.append(row)
        if len(candidates)!=1: raise ManagerError(f'Expected exactly one default state for {name}')
        row=candidates[0]
        if type(row.get('id')) is not int or row['id']<=0 or type(row.get('enabled')) is not bool:
            raise ManagerError(f'Invalid state for {name}')
        return row

    def read_policy(self):
        env=self._scope()
        threshold=self._state(THRESHOLD); guard=self._state(GUARD)
        if threshold['id']==guard['id'] or not threshold['enabled']:
            raise ManagerError('Invalid or disabled threshold feature')
        raw=threshold.get('feature_state_value')
        if isinstance(raw,dict):
            typ=raw.get('type'); raw=raw.get({'unicode':'string_value','int':'integer_value'}.get(typ,''))
        if type(raw) is int: value=raw; wire='int'
        elif isinstance(raw,str) and re.fullmatch(r'[0-9]{1,6}',raw): value=int(raw); wire='string'
        else: raise ManagerError('Threshold must be an integer or integer string')
        if not 1<=value<=100000: raise ManagerError('Threshold outside supported range')
        return Snapshot(Policy(value,guard['enabled']),threshold['id'],guard['id'],wire,env['use_v2_feature_versioning'],env.get('project'))

    def _write(self, snapshot, name, state_id, body):
        if name not in (THRESHOLD, GUARD): raise ManagerError('Feature not allowlisted')
        if not snapshot.versioned:
            self.api.request('PATCH',self.states_path+f'{state_id}/',body)
            return
        # Official CLI v2 uses the version-aware Management API. Never fall back
        # to an incompatible PATCH or retry a possibly applied change.
        executable=shutil.which('flagsmith')
        if not executable: raise ManagerError('Flagsmith CLI v2 required for this versioned environment')
        key=getattr(self.api,'_key',None)
        if not key: raise ManagerError('Missing CLI organisation credential')
        argv=[executable,'flag','update',name,'--environment',self._env_key,'--project',str(snapshot.project_id),'--api-url','https://api.flagsmith.com','--no-input','--json']
        if name==GUARD: argv+=['--enable']
        else: argv+=['--value',str(body['feature_state_value']),'--type','integer' if snapshot.threshold_wire_type=='int' else 'string']
        env={k:v for k,v in os.environ.items() if not k.startswith('FLAGSMITH_')}
        env['FLAGSMITH_API_KEY']=key
        try:
            result=subprocess.run(argv,env=env,capture_output=True,timeout=30,check=False)
        except (OSError,subprocess.TimeoutExpired): raise ManagerError('Versioned CLI request failed or timed out; outcome may be unknown') from None
        if result.returncode: raise ManagerError(f'Versioned CLI returned exit code {result.returncode}; inspect Flagsmith dashboard')

    @staticmethod
    def proposed_policy(snapshot):
        # Never weaken an already more protective threshold.
        return Policy(min(snapshot.policy.otp_threshold,50),True)

    def run(self, report, input_fn=input, output=print):
        """Only public mutation workflow. Exact lowercase y authorizes displayed proposal."""
        started=time.monotonic(); r=RiskReport.parse(report)
        ctx={'incident_id':r.incident_id,'run_id':r.run_id,'environment':self.environment_name}
        if self.shared:
            ctx.update(shared_environment=True,project_id=self.project_id,experiment_closed_attested=self.experiment_closed)
        before=target=None; confirmed=[]; attempted=[]
        try:
            if self.shared and not self.experiment_closed:
                raise ManagerError('Shared environment: stop experiment traffic, end the experiment, capture results and attest completion before rollout')
            before=self.read_policy(); target=self.proposed_policy(before)
            output(f'CHECKOUTSHIELD | INCIDENT SANDBOX | {r.incident_id}')
            if self.shared:
                output(f'Shared sandbox: {self.environment_name} (project {self.project_id}). Operator attests Track 01 is closed; not independently verified.')
            output(format_report(report, before.policy, target))
            ctx.update(previous=asdict(before.policy),proposed=asdict(target))
            self.audit.record('proposal',**ctx,affected_orders=r.affected_orders,exposure_cents=r.exposure_cents)
            if before.versioned and not shutil.which('flagsmith'):
                raise ManagerError('Install official Flagsmith CLI v2 before requesting approval in a versioned environment')
            if target==before.policy:
                self.audit.record('no_change',**ctx); output('Already protected. No writes.'); return 'no_change'
            try: answer=input_fn('Approve live Flagsmith policy update? [y/N]: ')
            except (EOFError,KeyboardInterrupt): answer=None
            approved=answer=='y'
            # Never log arbitrary operator input (could contain credentials).
            self.audit.record('approval_decision',**ctx,approved=approved,decision='approved' if approved else 'rejected')
            if not approved:
                output('Rejected. No policy changes made.'); return 'rejected'
            if self.read_policy()!=before:
                raise ManagerError('Policy drift since preview; new approval required')
            expected=before
            for name,state_id,body,next_policy in [
                (GUARD,before.guard_id,{'enabled':True},Policy(before.policy.otp_threshold,True)),
                (THRESHOLD,before.threshold_id,{'feature_state_value':target.otp_threshold if before.threshold_wire_type=='int' else str(target.otp_threshold)},target)]:
                if expected.policy==next_policy: continue
                if self.read_policy()!=expected: raise ManagerError('Policy drift before next write; new approval required')
                self.audit.record('write_attempt',**ctx,feature=name)
                attempted.append(name)
                self._write(expected,name,state_id,body)
                actual=self.read_policy()
                if (actual.policy!=next_policy or actual.threshold_wire_type!=before.threshold_wire_type or actual.versioned!=before.versioned or actual.project_id!=before.project_id or (not before.versioned and (actual.threshold_id,actual.guard_id)!=(before.threshold_id,before.guard_id))):
                    raise ManagerError(f'Verification failed for {name}')
                confirmed.append(name); expected=actual
                self.audit.record('write_verified',**ctx,feature=name,observed=asdict(actual.policy))
            final=self.read_policy()
            if final.policy!=target or final!=expected: raise ManagerError('Final policy verification failed')
            self.audit.record('rollout_verified',**ctx,observed=asdict(final.policy),duration_seconds=round(time.monotonic()-started,3))
            output(f'VERIFIED: OTP ${final.policy.otp_threshold} | Velocity ON (Admin API read-back).')
            return 'verified'
        except ManagerError as exc:
            observed=None
            if attempted:
                try: observed=asdict(self.read_policy().policy)
                except ManagerError: pass
            try: self.audit.record('rollout_error',**ctx,error=str(exc),attempted=attempted,confirmed=confirmed,observed=observed,duration_seconds=round(time.monotonic()-started,3))
            except ManagerError: output('Audit unavailable; inspect manually.')
            output(f'ERROR: {exc}. Confirmed writes: {confirmed}. Observed policy: {observed}. No automatic retry or rollback.')
            return 'error'

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--report',type=Path,help='Dan 1 incident JSON report')
    p.add_argument('--check',action='store_true',help='Read-only scope and policy check')
    p.add_argument('--shared-environment',action='store_true',help='Explicitly use one sandbox environment for both tracks')
    p.add_argument('--environment-name',help='Exact sandbox environment name, required in shared mode')
    p.add_argument('--project-id',type=int,help='Numeric sandbox project ID, required in shared mode')
    p.add_argument('--experiment-closed',action='store_true',help='Operator attestation: experiment stopped, results captured, incident-only traffic')
    args=p.parse_args(argv)
    try:
        env_key=os.environ.get('FLAGSMITH_INCIDENT_ENV_KEY')
        if args.shared_environment:
            alias=os.environ.get('FLAGSMITH_ENV_KEY')
            if alias and env_key and alias!=env_key:
                raise ManagerError('Conflicting shared environment keys')
            env_key=env_key or alias
        manager=FlagsmithManager(AdminAPI(os.environ.get('FLAGSMITH_ORG_KEY')),env_key,Audit(ROOT/'data/audit.jsonl'),os.environ.get('FLAGSMITH_EXPERIMENT_ENV_KEY'),shared=args.shared_environment,environment_name=args.environment_name,project_id=args.project_id,experiment_closed=args.experiment_closed)
        if args.check:
            print('Sandbox Admin API read-only check:',asdict(manager.read_policy().policy)); return 0
        if not args.report: p.error('--report required unless --check')
        with args.report.open(encoding='utf-8') as f: report=json.load(f)
        if not sys.stdin.isatty(): raise ManagerError('Live approval requires an interactive terminal')
        result=manager.run(report); return 1 if result=='error' else 0
    except (ManagerError,OSError,ValueError) as e:
        print('ERROR:',str(e) if isinstance(e,ManagerError) else 'Could not read risk report',file=sys.stderr); return 1

if __name__=='__main__': sys.exit(main())
