"""Bounded, loopback-only checkout simulator using exclusively synthetic fixtures."""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
from decimal import Decimal
import json
import random
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler
from uuid import uuid4
from pathlib import Path
from .risk_detector import atomic_json, identifier

ROOT = Path(__file__).resolve().parents[1]
FINAL = {'approved_1click','approved_after_otp','blocked_bin','blocked_failed_otp','abandoned'}
VARIANTS = {'instant_1click','step_up_otp'}

class SimulationError(Exception): pass

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

class LocalAPI:
    def __init__(self, base='http://127.0.0.1:8000'):
        try:
            u = urlsplit(base)
            port = u.port
        except ValueError:
            raise SimulationError('Invalid loopback API address') from None
        if u.scheme != 'http' or u.hostname != '127.0.0.1' or not port or u.netloc != f'127.0.0.1:{port}' or u.path not in ('','/') or u.query or u.fragment:
            raise SimulationError('Only explicit http://127.0.0.1:PORT targets are allowed')
        self.base = f'http://127.0.0.1:{port}'
        self.opener = build_opener(ProxyHandler({}), NoRedirect())
    def request(self, method, path, payload=None):
        if (method,path) not in {('GET','/health'),('POST','/checkout'),('POST','/verify-otp'),('POST','/abandon')}:
            raise SimulationError('Unsupported simulator endpoint')
        req = Request(self.base+path, method=method, headers={'Accept':'application/json','Content-Type':'application/json'},
                      data=None if payload is None else json.dumps(payload).encode())
        try:
            with self.opener.open(req,timeout=5) as res:
                raw=res.read(1_000_001)
                if len(raw)>1_000_000: raise SimulationError('Oversized response')
                result=json.loads(raw)
                if not isinstance(result,dict): raise SimulationError('Expected JSON object')
                return result
        except HTTPError as e:
            raise SimulationError(f'{path}: HTTP {e.code}; no automatic retries') from None
        except (URLError, OSError, ValueError):
            raise SimulationError(f'{path}: network or invalid JSON response; no automatic retries') from None


def fixtures(mode, seed, run_id, smoke=False):
    identifier(run_id)
    if mode not in ('incident','experiment'): raise SimulationError('Invalid mode')
    rng=random.Random(seed)
    normal, risky = ((4,2) if smoke else (35,15)) if mode=='incident' else ((6,2) if smoke else (320,80))
    plan=[]
    for i in range(normal+risky):
        risk=i>=normal
        # Fictional group labels, never real card numbers or external payments.
        amount=rng.randint(115,175) if risk else rng.randint(30,180)
        fixture={'order_id':f'{run_id}-o{i:03d}','run_id':run_id,'user_id':f'{run_id}-u{i:03d}',
                 'amount':amount,'card_bin':'TEST_RISK_A' if risk else 'TEST_NORMAL_A',
                 'orders_last_10m':4 if risk else 1,'is_fraud_sim':risk}
        # Fixed predeclared synthetic abandonment model (experiment only).
        abandon = rng.random() < .10
        plan.append((fixture, abandon))
    if mode=='experiment': rng.shuffle(plan)
    return plan


def validate_response(result, fixture, mode, source, final=False):
    if result.get('order_id')!=fixture['order_id']:
        raise SimulationError('Response order ID missing or mismatched')
    if not final and (result.get('mode')!=mode or result.get('flags_source')!=source or result.get('flow_variant') not in VARIANTS):
        raise SimulationError('Checkout mode/source/variant differs from shared contract')
    # Finalization endpoints may omit mode/source/variant; never accept contradictions.
    if final and any(k in result and result[k]!=v for k,v in [('mode',mode),('flags_source',source)]):
        raise SimulationError('Finalization mode or source changed')
    status=result.get('status')
    if not isinstance(status,str) or status not in (FINAL if final else FINAL | {'otp_required'}):
        raise SimulationError('Unknown checkout status')
    return status


def run(api, mode, run_id, seed=42, smoke=False, allow_mock=False, delay=.10, output=print, sleeper=time.sleep):
    if len(run_id)>80: raise SimulationError('Run ID must be at most 80 characters')
    plan=fixtures(mode,seed,run_id,smoke)
    health=api.request('GET','/health')
    source=health.get('flags_source')
    if health.get('ok') is not True or health.get('mode')!=mode or (source!='flagsmith' and not (allow_mock and source=='mock')):
        raise SimulationError('Backend unhealthy, wrong mode, or unapproved flags source')
    output(f'SYNTHETIC ONLY | {mode} | source={source} | run={run_id} | seed={seed} | planned={len(plan)}')
    if mode=='experiment': output('Model assumption: 10% preassigned abandonment propensity for legitimate OTP sessions; not real customer evidence.')
    counts=Counter(); metrics=defaultdict(Counter); exposure=0; completed=0; errors=[]; requests=0
    for fixture, abandon in plan:
        try:
            sleeper(delay); requests+=1
            initial=api.request('POST','/checkout',fixture)
            status=validate_response(initial,fixture,mode,source)
            variant=initial['flow_variant']; cohort='risky' if fixture['is_fraud_sim'] else 'legitimate'
            metrics[variant][cohort+'_observed']+=1
            if status=='otp_required':
                metrics[variant][cohort+'_otp_required']+=1
                should_abandon=mode=='experiment' and not fixture['is_fraud_sim'] and abandon
                endpoint='/abandon' if should_abandon else '/verify-otp'
                payload={'order_id':fixture['order_id']}
                if not should_abandon: payload['code']='123456' # dummy sandbox code only
                sleeper(delay); requests+=1
                final=api.request('POST',endpoint,payload)
                if 'flow_variant' in final and final['flow_variant']!=variant: raise SimulationError('Variant changed during checkout')
                status=validate_response(final,fixture,mode,source,final=True)
            counts[status]+=1; completed+=1
            if status in ('approved_1click','approved_after_otp'):
                metrics[variant][cohort+'_approved']+=1
                if fixture['is_fraud_sim']: exposure+=fixture['amount']*100
            output(f"{fixture['order_id']} | ${fixture['amount']:.2f} | {cohort} | {variant} | {status}")
        except SimulationError as e:
            errors.append({'order_id':fixture['order_id'],'error':str(e)})
            output(f'ERROR {fixture["order_id"]}: {e}; stopped to avoid unreliable evidence.')
            break
    summary={'status':'complete' if not errors else 'incomplete','mode':mode,'run_id':run_id,'flags_source':source,'seed':seed,
             'synthetic_only':True,'planned_orders':len(plan),'completed_orders':completed,'post_requests_attempted':requests,
             'outcomes':dict(counts),'by_variant':{k:dict(v) for k,v in metrics.items()},
             'simulated_risky_approved_cents':exposure,'errors':errors,
             'assumption':'Preassigned 10% synthetic legitimate OTP abandonment' if mode=='experiment' else 'No modeled legitimate abandonment'}
    output(f"SUMMARY {completed}/{len(plan)} | outcomes={dict(counts)} | synthetic risky approvals=${Decimal(exposure)/100:,.2f}")
    return summary


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--mode',choices=['incident','experiment'],default='incident')
    p.add_argument('--base-url',default='http://127.0.0.1:8000')
    p.add_argument('--run-id',default=None,help='Fresh unique ID each run')
    p.add_argument('--seed',type=int,default=42)
    p.add_argument('--smoke',action='store_true')
    p.add_argument('--allow-mock',action='store_true',help='Explicitly permit backend flags_source=mock for local testing only')
    p.add_argument('--delay',type=float,default=.10,help='Seconds between requests (0.10–5)')
    p.add_argument('--output',type=Path,default=None)
    args=p.parse_args(argv)
    if not .10<=args.delay<=5: p.error('--delay must be 0.10–5 seconds')
    run_id=args.run_id or f'{args.mode}-{uuid4().hex[:12]}'
    try:
        identifier(run_id)
        path=args.output or ROOT/'data'/f'simulation-{run_id}.json'
        if path.exists(): raise SimulationError('Output exists; use a fresh run ID/output to prevent replay')
        result=run(LocalAPI(args.base_url),args.mode,run_id,args.seed,args.smoke,args.allow_mock,args.delay)
        atomic_json(path,result); print(f'Summary: {path}')
        return 0 if result['status']=='complete' else 1
    except (SimulationError,ValueError,OSError) as e:
        print(f'ERROR: {e}',file=sys.stderr); return 1

if __name__=='__main__': raise SystemExit(main())
