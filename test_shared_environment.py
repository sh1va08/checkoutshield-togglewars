import unittest
import tempfile
import json
from pathlib import Path
from test_flagsmith_manager import FakeAPI, REPORT
from agent.flagsmith_manager import FlagsmithManager, Audit, ManagerError

class SharedTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'audit.jsonl'; self.api=FakeAPI(); self.api.name='Development'
    def manager(self, **kw):
        opts=dict(shared=True,environment_name='Development',project_id=42,experiment_closed=True); opts.update(kw)
        return FlagsmithManager(self.api,'test-key',Audit(self.path),'test-key',**opts)
    def test_shared_approved(self):
        self.assertEqual(self.manager().run(REPORT,lambda _: 'y',lambda _:None),'verified')
        self.assertEqual(len(self.api.writes),2)
        last=json.loads(self.path.read_text().splitlines()[-1]); self.assertTrue(last['experiment_closed_attested']); self.assertEqual(last['project_id'],42)
    def test_shared_rejected(self):
        self.assertEqual(self.manager().run(REPORT,lambda _: 'yes',lambda _:None),'rejected'); self.assertFalse(self.api.writes)
    def test_no_attestation(self):
        def no_prompt(_): self.fail('Must not ask for approval')
        self.assertEqual(self.manager(experiment_closed=False).run(REPORT,no_prompt,lambda _:None),'error'); self.assertFalse(self.api.writes)
    def test_read_only_without_attestation(self):
        self.assertEqual(self.manager(experiment_closed=False).read_policy().policy.otp_threshold,200); self.assertFalse(self.api.writes)
    def test_wrong_project(self):
        self.assertEqual(self.manager(project_id=43).run(REPORT,lambda _: 'y',lambda _:None),'error'); self.assertFalse(self.api.writes)
    def test_wrong_name(self):
        self.assertEqual(self.manager(environment_name='Other').run(REPORT,lambda _: 'y',lambda _:None),'error'); self.assertFalse(self.api.writes)
    def test_required_scope(self):
        for kw in [dict(project_id=None),dict(environment_name=None)]:
            with self.assertRaises(ManagerError): self.manager(**kw)
    def test_shared_different_keys(self):
        with self.assertRaises(ManagerError): FlagsmithManager(self.api,'test-key',Audit(self.path),'other',shared=True,environment_name='Development',project_id=42)
    def test_scope_drift(self):
        def change(_): self.api.name='Other'; return 'y'
        self.assertEqual(self.manager().run(REPORT,change,lambda _:None),'error'); self.assertFalse(self.api.writes)
