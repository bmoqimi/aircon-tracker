import unittest
from simulation import Study
class Simulation(unittest.TestCase):
    def test_safety_and_delays(self):
        s=Study()
        def step(t,v,**kw):
            return s.step(t,"Space heating",v,t,"medium",heating=True,independent=True,**kw)[0]
        self.assertEqual(step(100,20),"ABSTAIN")
        s.enabled=True
        self.assertEqual([step(t,26) for t in (160,220,280)],["WAIT","WAIT","WOULD_INHIBIT"])
        self.assertEqual(step(340,31),"WAIT")
        self.assertEqual([step(t,34) for t in (400,460,520)],["WAIT","WAIT","WOULD_RESTORE"])
        self.assertEqual(step(580,22,override=True),"ABSTAIN")
        self.assertEqual(step(640,None),"ABSTAIN")
        self.assertEqual(step(1000,25),"ABSTAIN")
        self.assertEqual(s.step(1060,"Cooling",20,1060,"medium",heating=True,independent=True)[0],"ABSTAIN")
    def test_override_protection_and_changing_fan(self):
        s=Study(enabled=True,delay=0)
        def step(t,mode="Hot water",fan="medium",independent=True):
            return s.step(t,mode,24,t,fan,heating=True,independent=independent)[0]
        self.assertEqual(step(100,independent=False),"ABSTAIN")
        self.assertEqual(step(120),"WOULD_INHIBIT")
        self.assertEqual(step(140,fan="high"),"ABSTAIN")
        self.assertFalse(s.inhibited)
        self.assertEqual(step(160,"Defrost reported"),"WOULD_INHIBIT")
        for mode in ("Freeze protection","Legionella","Cooling",None,"Unknown","unexpected"):
            self.assertEqual(step(180,mode),"ABSTAIN")
        self.assertEqual(step(200,fan="off"),"ABSTAIN")
        self.assertEqual(s.original,"")

    def test_hysteresis_sensor_and_independent_restore_delay(self):
        s=Study(enabled=True,delay=30,restore_delay=60)
        def step(t,sample,v,mode="Space heating"):
            return s.step(t,mode,v,sample,"high",heating=True,independent=True)
        self.assertEqual(step(100,100,26)[0],"WAIT")
        self.assertEqual(step(135,100,26)[0],"WAIT")
        self.assertEqual(step(160,160,26)[0],"WOULD_INHIBIT")
        self.assertEqual(step(190,190,35,"Hot water")[0],"WAIT")
        self.assertEqual(step(220,220,35)[0],"WAIT")
        self.assertEqual(step(250,250,35)[0],"WAIT")
        self.assertEqual(step(280,280,35),("WOULD_RESTORE","high"))
        self.assertEqual(step(300,290,float("nan"))[0],"ABSTAIN")
        self.assertEqual(step(320,400,24)[0],"ABSTAIN")
