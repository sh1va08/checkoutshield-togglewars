import contextlib
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from agent.risk_detector import detect, cents, main as detector_main
from agent.simulate_orders import LocalAPI, SimulationError, fixtures, run

NOW=datetime(2026,11,27,14,0,tzinfo=timezone.utc)

def row(i, **kw):
    return dict(timestamp=NOW.isoformat(), order_id=f'o{i}',run_id='test-run',mode='incident',amount=145,
                otp_threshold=200,velocity_guard=False,orders_last_10m=4,status='approved_1click',**{}) | kw

class DetectorTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.path=Path(self.temp.name)/'orders.jsonl'
    def tearDown(self): self.temp.cleanup()
    def write(self,rows):
        self.path.write_text(''.join((r if isinstance(r,str) else json.dumps(r))+'\n' for r in rows))
    def check(self,rows):
        self.write(rows); return detect(self.path,'test-run',NOW)
    def test_normal(self): self.assertEqual(self.check([row(i,orders_last_10m=1) for i in range(15)])['status'],'no_incident')
    def test_suspicious_and_money(self):
        report=self.check([row(i,amount=a) for i,a in enumerate(['115.01','120.25','145.50','165.99','175.00'])])
        self.assertEqual(report['affected_orders'],5); self.assertEqual(report['exposure_cents'],72175); self.assertTrue(report['incident_id'].startswith('incident-'))
    def test_below_minimum(self): self.assertEqual(self.check([row(i) for i in range(4)])['affected_orders'],0)
    def test_threshold_edges(self):
        report=self.check([row(i,amount=a) for i,a in enumerate([100,100,150,'199.99',100,'99.99',200,201])]); self.assertEqual(report['affected_orders'],5); self.assertEqual(report['exposure_cents'],64999)
    def test_ignore_truth_labels(self): self.assertEqual(self.check([row(i,is_fraud_sim=False) for i in range(5)])['affected_orders'],5)
    def test_ignore_non_approvals(self): self.assertEqual(self.check([row(i,status=s) for i,s in enumerate(['otp_required','approved_after_otp','blocked_bin','blocked_failed_otp','abandoned']*2)])['affected_orders'],0)
    def test_dedup_latest(self): self.assertEqual(self.check([row(i) for i in range(5)]+[row(0,status='blocked_failed_otp'),row(1),row(1)])['affected_orders'],0)
    def test_last_25(self):
        r=self.check([row(i) for i in range(5)]+[row(i+5,orders_last_10m=1) for i in range(25)])
        self.assertEqual(r['records_read'],25);self.assertEqual(r['affected_orders'],0)
    def test_scope_isolation(self): self.assertEqual(self.check([row(i,mode='experiment') for i in range(5)]+[row(i+5,run_id='other') for i in range(5)])['affected_orders'],0)
    def test_window(self):
        r=self.check([row(i,timestamp=(NOW-timedelta(minutes=11)).isoformat()) for i in range(5)]+[row(i+5,timestamp=(NOW+timedelta(seconds=1)).isoformat()) for i in range(5)]);self.assertEqual(r['affected_orders'],0)
    def test_invalid(self):
        r=self.check(['{bad','null',row(1,amount='NaN'),row(2,orders_last_10m=True),row(3,amount='1.001'),row(4,timestamp='no'),{'mode':'incident','run_id':'test-run','order_id':'missing'}]);self.assertEqual(r['invalid_records'],7);self.assertEqual(r['affected_orders'],0)
    def test_invalid_latest_suppresses_previous(self): self.assertEqual(self.check([row(i) for i in range(5)]+[row(0,amount='bad')])['affected_orders'],0)
    def test_missing_log(self):
        with self.assertRaises(FileNotFoundError): detect(self.path,'test-run',NOW)
    def test_empty(self): self.assertEqual(self.check([])['records_read'],0)
    def test_distinct_policy_clusters(self): self.assertEqual(self.check([row(i) for i in range(3)]+[row(i+3,otp_threshold=180) for i in range(3)])['affected_orders'],0)
    def test_money(self):
        self.assertEqual(cents('0.01'),1);self.assertEqual(cents('19.99'),1999)
        for v in [True,-1,0,'Infinity','NaN','0.001',None]:
            with self.subTest(v=v),self.assertRaises(ValueError): cents(v)
    def test_stale_report_invalidated_on_missing_file(self):
        out=self.path.with_name('risk_report.json');out.write_text('{"incident_id":"old","affected_orders":5,"exposure_cents":100}')
        with contextlib.redirect_stderr(io.StringIO()): code=detector_main(['--log',str(self.path),'--output',str(out),'--run-id','test-run'])
        self.assertEqual(code,1);self.assertNotIn('incident_id',json.loads(out.read_text()))

class FixtureServer(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def reply(self,body,code=200):
        self.send_response(code);self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(json.dumps(body).encode())
    def do_GET(self): self.reply({'ok':True,'mode':self.server.mode,'flags_source':'mock'})
    def do_POST(self):
        s=self.server; p=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if s.fail: return self.reply({'error':'fixture failure'},503)
        if self.path=='/checkout':
            s.orders[p['order_id']]=p
            variant='step_up_otp' if s.mode=='experiment' and len(s.orders)%2==0 else 'instant_1click'
            status='otp_required' if variant=='step_up_otp' or p['amount']>=s.threshold or (s.guard and p['orders_last_10m']>=3) else 'approved_1click'
        else:
            p=s.orders[p['order_id']];variant=None
            status='abandoned' if self.path=='/abandon' else 'blocked_failed_otp' if p['is_fraud_sim'] else 'approved_after_otp'
        with s.log.open('a') as f: f.write(json.dumps(p|dict(timestamp=datetime.now(timezone.utc).isoformat(),mode=s.mode,otp_threshold=s.threshold,velocity_guard=s.guard,status=status))+'\n')
        response={'order_id':p['order_id'],'status':status,'mode':s.mode,'flags_source':'mock'}
        if variant: response['flow_variant']=variant
        self.reply(response)

class SimulatorTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.log=Path(self.temp.name)/'orders.jsonl'
        self.server=ThreadingHTTPServer(('127.0.0.1',0),FixtureServer)
        self.server.mode='incident';self.server.threshold=200;self.server.guard=False;self.server.fail=False;self.server.orders={};self.server.log=self.log
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.api=LocalAPI(f'http://127.0.0.1:{self.server.server_port}')
    def tearDown(self): self.server.shutdown();self.server.server_close();self.thread.join();self.temp.cleanup()
    def sim(self,run_id='test-run',**kw): return run(self.api,kw.pop('mode','incident'),run_id,allow_mock=True,output=lambda *a:None,sleeper=lambda *a:None,**kw)
    def test_actual_loopback_pre_post(self):
        before=self.sim(); report=detect(self.log,'test-run');self.assertEqual(before['completed_orders'],50);self.assertEqual(before['outcomes'],{'approved_1click':50});self.assertEqual(report['affected_orders'],15);self.assertEqual(report['exposure_cents'],before['simulated_risky_approved_cents'])
        self.server.threshold=50;self.server.guard=True
        after=self.sim('after');self.assertEqual(after['completed_orders'],50);self.assertEqual(after['outcomes']['blocked_failed_otp'],15);self.assertEqual(after['simulated_risky_approved_cents'],0);self.assertEqual(detect(self.log,'after')['affected_orders'],0)
        self.assertEqual(sum(after['outcomes'].get(s,0) for s in ['approved_1click','approved_after_otp']),35)
    def test_experiment_mode(self):
        self.server.mode='experiment';r=self.sim('experiment-run',mode='experiment',smoke=True)
        self.assertEqual(r['completed_orders'],8);self.assertEqual(set(r['by_variant']),{'instant_1click','step_up_otp'})
        self.assertEqual(detect(self.log,'experiment-run')['affected_orders'],0)
    def test_wrong_mode(self):
        with self.assertRaises(SimulationError): self.sim(mode='experiment')
        self.assertFalse(self.server.orders)
    def test_mock_requires_permission(self):
        with self.assertRaises(SimulationError): run(self.api,'incident','test-run',output=lambda *a:None)
    def test_http_failure(self):
        self.server.fail=True;r=self.sim();self.assertEqual(r['status'],'incomplete');self.assertEqual(r['completed_orders'],0);self.assertEqual(r['post_requests_attempted'],1)
    def test_seed_reproducibility(self):
        a=fixtures('incident',42,'a');b=fixtures('incident',42,'b');self.assertEqual([(x['amount'],x['is_fraud_sim'],y) for x,y in a],[(x['amount'],x['is_fraud_sim'],y) for x,y in b]);self.assertNotEqual(a[0][0]['order_id'],b[0][0]['order_id'])
    def test_non_loopback_refused(self):
        for url in ['https://example.com','http://localhost:8000','http://127.0.0.1:8000@evil.test','http://127.0.0.1:8000/checkout','http://127.0.0.1:8000?x=y']:
            with self.subTest(url=url),self.assertRaises(SimulationError): LocalAPI(url)

if __name__=='__main__':unittest.main()
