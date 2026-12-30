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
