import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError, URLError
from unittest.mock import Mock, patch
from agent.flagsmith_manager import (AdminAPI, Audit, FlagsmithManager, ManagerError, Policy, RiskReport)

REPORT={'incident_id':'incident-test','run_id':'run-001','mode':'incident','affected_orders':12,'exposure_cents':174000}

class FakeAPI:
    def __init__(self):
        self.guard=False; self.threshold='200'; self.name='Incident'; self.v2=False
        self.writes=[]; self.fail=None; self.ignore=None; self.read_fail=False; self._key='fake-token'
    def request(self,method,path,payload=None):
        if method=='GET':
            if self.read_fail: raise ManagerError('GET HTTP 503')
            if path.endswith('environments/test-key/'):
                return {'name':self.name,'use_v2_feature_versioning':self.v2,'minimum_change_request_approvals':0,'project':42}
            if 'feature_name=otp_trigger_amount' in path:
                return {'results':[{'id':101,'feature':1,'enabled':True,'feature_state_value':self.threshold,'identity':None,'feature_segment':None}],'next':None}
            if 'feature_name=strict_velocity_check' in path:
                return [{'id':102,'feature':2,'enabled':self.guard,'feature_state_value':None,'identity':None,'feature_segment':None}]
            raise AssertionError(path)
        assert method=='PATCH'
        self.writes.append((path,payload))
        if self.fail==path.split('/')[-2]: raise ManagerError('PATCH HTTP 503')
        if self.ignore==path.split('/')[-2]: return {}
        if path.endswith('/102/'): self.guard=payload['enabled']
        elif path.endswith('/101/'): self.threshold=payload['feature_state_value']
        else: raise AssertionError(path)
        return {}

class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'audit.jsonl'; self.api=FakeAPI(); self.output=[]
        self.manager=FlagsmithManager(self.api,'test-key',Audit(self.path),'experiment-key')
    def run_gate(self,answer='y'):
        return self.manager.run(REPORT,lambda _:answer,self.output.append)
    def records(self): return [json.loads(x) for x in self.path.read_text().splitlines()]
    def test_approval(self):
        self.assertEqual(self.run_gate(),'verified'); self.assertEqual(self.api.threshold,'50'); self.assertTrue(self.api.guard)
        self.assertEqual([p.split('/')[-2] for p,_ in self.api.writes],['102','101'])
        events=[x['event'] for x in self.records()]; self.assertLess(events.index('approval_decision'),events.index('write_attempt')); self.assertEqual(events[-1],'rollout_verified')
    def test_rejection(self):
        self.assertEqual(self.run_gate('n'),'rejected'); self.assertEqual(self.api.writes,[]); self.assertFalse(self.records()[-1]['approved'])
    def test_invalid(self):
        for value in ['Y','yes',' y','y ','','1','true','n','no','secret-text']:
            with self.subTest(value=value): self.assertEqual(self.run_gate(value),'rejected')
        self.assertEqual(self.api.writes,[]); self.assertNotIn('secret-text',self.path.read_text())
    def test_eof_interrupt(self):
        for exception in [EOFError,KeyboardInterrupt]:
            def stopped(_): raise exception()
            self.assertEqual(self.manager.run(REPORT,stopped,self.output.append),'rejected')
        self.assertFalse(self.api.writes)
    def test_read_failure(self):
        self.api.read_fail=True; self.assertEqual(self.run_gate(),'error'); self.assertFalse(self.api.writes)
    def test_first_write_failure(self):
        self.api.fail='102'; self.assertEqual(self.run_gate(),'error'); self.assertEqual(len(self.api.writes),1); self.assertFalse(self.api.guard)
    def test_partial_failure(self):
        self.api.fail='101'; self.assertEqual(self.run_gate(),'error'); self.assertTrue(self.api.guard); self.assertEqual(self.api.threshold,'200')
        self.assertEqual(self.records()[-1]['confirmed'],['strict_velocity_check']); self.assertEqual(self.records()[-1]['observed'],{'otp_threshold':200,'velocity_guard':True})
    def test_verification_mismatch(self):
        self.api.ignore='102'; self.assertEqual(self.run_gate(),'error'); self.assertEqual(len(self.api.writes),1)
    def test_policy_drift(self):
        def change(_): self.api.threshold='180'; return 'y'
        self.assertEqual(self.manager.run(REPORT,change,self.output.append),'error'); self.assertFalse(self.api.writes)
    def test_wrong_scope(self):
        self.api.name='Experiment'; self.assertEqual(self.run_gate(),'error'); self.assertFalse(self.api.writes)
    @patch('agent.flagsmith_manager.shutil.which',return_value=None)
    def test_v2_without_cli_refused(self,_):
        self.api.v2=True; self.assertEqual(self.run_gate(),'error'); self.assertFalse(self.api.writes)
    @patch('agent.flagsmith_manager.shutil.which',return_value='/fake/flagsmith')
    @patch('agent.flagsmith_manager.subprocess.run')
    def test_v2_approved_cli(self,run,_):
        self.api.v2=True
        def invoke(argv,**kwargs):
            self.assertIn('--no-input',argv); self.assertIn('test-key',argv); self.assertIn('42',argv)
            self.assertNotIn('fake-token',argv); self.assertEqual(kwargs['env']['FLAGSMITH_API_KEY'],'fake-token')
            if argv[3]=='strict_velocity_check': self.api.guard=True
            else: self.api.threshold='50'
            return Mock(returncode=0)
        run.side_effect=invoke
        self.assertEqual(self.run_gate(),'verified'); self.assertEqual(run.call_count,2); self.assertFalse(self.api.writes)
    @patch('agent.flagsmith_manager.shutil.which',return_value='/fake/flagsmith')
    @patch('agent.flagsmith_manager.subprocess.run')
    def test_v2_reject_no_cli_call(self,run,_):
        self.api.v2=True; self.assertEqual(self.run_gate('n'),'rejected'); run.assert_not_called()
    @patch('agent.flagsmith_manager.shutil.which',return_value='/fake/flagsmith')
    @patch('agent.flagsmith_manager.subprocess.run',return_value=Mock(returncode=1))
    def test_v2_cli_failure(self,run,_):
        self.api.v2=True; self.assertEqual(self.run_gate(),'error'); self.assertEqual(run.call_count,1)
    def test_same_keys_refused(self):
        with self.assertRaises(ManagerError): FlagsmithManager(self.api,'test-key',Audit(self.path),'test-key')
    def test_invalid_report(self):
        with self.assertRaises(ManagerError): self.manager.run({**REPORT,'mode':'experiment'})
        self.assertFalse(self.api.writes)
    def test_already_protected(self):
        self.api.guard=True; self.api.threshold='50'; self.assertEqual(self.run_gate(),'no_change'); self.assertFalse(self.api.writes)
    def test_never_weakens(self):
        self.api.threshold='20'; self.assertEqual(self.run_gate(),'verified'); self.assertEqual(len(self.api.writes),1); self.assertEqual(self.api.threshold,'20')
    def test_integer_value_preserved(self):
        self.api.threshold=200; self.assertEqual(self.run_gate(),'verified'); self.assertEqual(self.api.threshold,50); self.assertIs(type(self.api.threshold),int)
    def test_nested_value_read(self):
        self.api.threshold={'type':'unicode','string_value':'200','integer_value':None}; self.assertEqual(self.manager.read_policy().policy,Policy(200,False))
    def test_audit_failure_blocks_writes(self):
        bad=Mock(); bad.record.side_effect=ManagerError('audit unavailable'); self.manager.audit=bad
        self.assertEqual(self.run_gate(),'error'); self.assertFalse(self.api.writes)

class TransportTests(unittest.TestCase):
    def test_http_error_redacted(self):
        api=AdminAPI('secret-token'); api._opener=Mock(); api._opener.open.side_effect=HTTPError('https://api.flagsmith.com/secret',403,'secret-token',{},None)
        with self.assertRaisesRegex(ManagerError,'HTTP 403') as c: api.request('PATCH','environments/test/featurestates/1/',{'enabled':True})
        self.assertNotIn('secret-token',str(c.exception))
    def test_timeout(self):
        api=AdminAPI('secret-token'); api._opener=Mock(); api._opener.open.side_effect=URLError('secret-token')
        with self.assertRaisesRegex(ManagerError,'network/response failure'): api.request('GET','environments/test/')
    def test_foreign_host_refused(self):
        api=AdminAPI('secret-token'); api._opener=Mock()
        with self.assertRaises(ManagerError): api.request('GET','https://example.com/api/v1/')
        api._opener.open.assert_not_called()

if __name__=='__main__': unittest.main()
