"""Deterministic risk detector for CheckoutShield's local synthetic incident log."""
from __future__ import annotations
import argparse
from collections import deque, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
ID = re.compile(r'[A-Za-z0-9_.-]{1,100}\Z')
STATUSES = {'approved_1click', 'approved_after_otp', 'otp_required', 'blocked_bin', 'blocked_failed_otp', 'abandoned'}
MIN_CLUSTER = 5
WINDOW = timedelta(minutes=10)
TAIL = 25


def cents(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ValueError('invalid amount')
    try:
        n = Decimal(str(value))
        if not n.is_finite() or not 0 < n <= 1_000_000 or n.as_tuple().exponent < -2:
            raise ValueError('invalid amount')
        return int(n * 100)
    except (InvalidOperation, OverflowError):
        raise ValueError('invalid amount') from None


def identifier(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError('invalid identifier')
    return value


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError('invalid timestamp')
    t = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if t.tzinfo is None:
        raise ValueError('timestamp must be timezone-aware')
    return t.astimezone(timezone.utc)


def parse(row):
    if not isinstance(row, dict):
        raise ValueError('record is not an object')
    order = identifier(row['order_id'])
    run = identifier(row['run_id'])
    t = timestamp(row['timestamp'])
    status = row['status']
    velocity = row['orders_last_10m']
    guard = row['velocity_guard']
    if status not in STATUSES or type(velocity) is not int or not 0 <= velocity <= 10000 or type(guard) is not bool:
        raise ValueError('invalid transaction status or policy')
    if row['mode'] not in ('incident', 'experiment'):
        raise ValueError('invalid mode')
    return dict(order_id=order, run_id=run, timestamp=t, status=status,
                amount_cents=cents(row['amount']), threshold_cents=cents(row['otp_threshold']),
                orders_last_10m=velocity, velocity_guard=guard, mode=row['mode'])


def read_tail(path):
    # Bounded memory: only 25 most recent nonblank physical records retained.
    with Path(path).open(encoding='utf-8', errors='replace') as f:
        return deque((line for line in f if line.strip()), maxlen=TAIL)


def detect(path, run_id, now=None):
    identifier(run_id)
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError('now must be timezone-aware')
    lines = read_tail(path)
    latest = {}
    invalid = ignored = 0
    # File append order is authoritative; a malformed latest record with a
    # recognizable order ID suppresses its earlier state rather than counting it.
    for line in reversed(lines):
        try:
            raw = json.loads(line)
        except (ValueError, RecursionError):
            invalid += 1
            continue
        if not isinstance(raw, dict):
            invalid += 1
            continue
        if raw.get('mode') not in ('incident', 'experiment') or not isinstance(raw.get('run_id'), str):
            invalid += 1
            continue
        if raw['mode'] != 'incident' or raw['run_id'] != run_id:
            ignored += 1
            continue
        try:
            order_id = identifier(raw['order_id'])
        except (ValueError, KeyError):
            invalid += 1
            continue
        if order_id in latest:
            ignored += 1
            continue
        latest[order_id] = None
        try:
            latest[order_id] = parse(raw)
        except (ValueError, KeyError, TypeError, OverflowError):
            invalid += 1
    groups = defaultdict(list)
    for r in latest.values():
        if r is None:
            continue
        if not now - WINDOW <= r['timestamp'] <= now:
            ignored += 1
            continue
        # Do not consult is_fraud_sim, card identifiers, or experiment assignment.
        # Only approvals that bypassed OTP, high velocity and the upper half of
        # the logged threshold contribute to this particular incident rule.
        a, threshold = r['amount_cents'], r['threshold_cents']
        if r['status'] == 'approved_1click' and r['orders_last_10m'] >= 3 and threshold <= 2*a and a < threshold:
            groups[(threshold, r['velocity_guard'])].append(r)
    clusters = []
    for (threshold, guard), records in sorted(groups.items()):
        records.sort(key=lambda r: (r['timestamp'],r['order_id']))
        if len(records) >= MIN_CLUSTER:
            clusters.append({'otp_threshold_cents':threshold, 'velocity_guard':guard,
                             'affected_orders':len(records), 'exposure_cents':sum(r['amount_cents'] for r in records),
                             'min_amount_cents':min(r['amount_cents'] for r in records),
                             'max_amount_cents':max(r['amount_cents'] for r in records),
                             'order_ids':[r['order_id'] for r in records],
                             'first_seen':records[0]['timestamp'].isoformat(), 'last_seen':records[-1]['timestamp'].isoformat()})
    order_ids = sorted(o for c in clusters for o in c['order_ids'])
    result = {'status':'detected' if clusters else 'no_incident', 'mode':'incident', 'run_id':run_id,
              'evaluated_at':now.isoformat(), 'records_read':len(lines), 'invalid_records':invalid,
              'ignored_records':ignored, 'unique_valid_orders':sum(r is not None for r in latest.values()),
              'affected_orders':len(order_ids), 'exposure_cents':sum(c['exposure_cents'] for c in clusters),
              'clusters':clusters, 'synthetic_only':True,
              'rule':'approved_1click; velocity >= 3; amount in upper half below logged OTP threshold; 5+ within 10 minutes under same policy'}
    if clusters:
        result['incident_id'] = 'incident-' + hashlib.sha256(json.dumps([run_id,order_ids]).encode()).hexdigest()[:20]
    return result


def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as f:
            tmp = Path(f.name)
            json.dump(data, f, indent=2, allow_nan=False); f.write('\n'); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp is not None and tmp.exists():
            tmp.unlink()


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run-id', required=True, help='Exact incident run ID from simulator')
    p.add_argument('--log', type=Path, default=ROOT/'data/orders.jsonl')
    p.add_argument('--output', type=Path, default=ROOT/'data/risk_report.json')
    args = p.parse_args(argv)
    try:
        if args.log.resolve() == args.output.resolve():
            raise ValueError('log and output must be different files')
        # Invalidate any old report before evaluation so a failed read cannot
        # leave yesterday's valid incident ready for human approval.
        atomic_json(args.output, {'status':'not_evaluated','affected_orders':0,'exposure_cents':0})
        report = detect(args.log,args.run_id)
        atomic_json(args.output,report)
    except (OSError, ValueError) as e:
        print(f'Detector error: {e}; do not use a previous report.', file=sys.stderr)
        return 1
    print(f"Records: {report['records_read']} | invalid: {report['invalid_records']} | ignored: {report['ignored_records']}")
    print(f"{report['status'].upper()} | affected orders: {report['affected_orders']} | synthetic approved exposure: ${Decimal(report['exposure_cents'])/100:,.2f}")
    print(f'Report: {args.output}')
    if report['invalid_records']:
        print('Warning: malformed records were excluded; inspect backend log quality.')
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
