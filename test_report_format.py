import unittest
from agent.flagsmith_manager import format_report, Policy

class ReportTests(unittest.TestCase):
    def report(self):
        return {'incident_id':'test-1','run_id':'demo','mode':'incident','affected_orders':5,'exposure_cents':72525,
                'clusters':[{'min_amount_cents':14000,'max_amount_cents':15000,'affected_orders':5,'exposure_cents':72525,'otp_threshold_cents':20000}]}
    def test_exact_range_and_money(self):
        text=format_report(self.report(),Policy(200,False),Policy(50,True))
        for expected in ('$725.25','$140.00–$150.00','historical OTP cutoff $200.00','OTP $50','not actual loss'):
            self.assertIn(expected,text)
    def test_live_and_historical_distinct(self):
        text=format_report(self.report(),Policy(20,True),Policy(20,True))
        self.assertIn('Current Policy: OTP $20',text)
        self.assertIn('historical OTP cutoff $200.00',text)
        self.assertNotIn('OTP $50',text)
    def test_old_report(self):
        r=self.report(); del r['clusters']; text=format_report(r,Policy(200,False),Policy(50,True))
        self.assertIn('$725.25',text); self.assertNotIn('Observed cluster',text)
    def test_inconsistent_cluster(self):
        r=self.report(); r['clusters'][0]['exposure_cents']=70000
        self.assertNotIn('Observed cluster',format_report(r,Policy(200,False),Policy(50,True)))
    def test_bad_optional_data(self):
        r=self.report(); r['clusters'][0]['min_amount_cents']='14000'
        self.assertNotIn('Observed cluster',format_report(r,Policy(200,False),Policy(50,True)))
if __name__=='__main__': unittest.main()
