import copy, json, unittest
from pathlib import Path
from director import validate, assemble, cache_key, VOICE, SR

class TestDirector(unittest.TestCase):
    def setUp(self):
        self.plan={"voice":VOICE,"segments":[{"id":"a","intent":"hook","text":"你好","rate":50,"pause_ms":200},{"id":"b","intent":"end","text":"再见","rate":45,"pause_ms":0}]}
    def test_plan(self):
        self.assertEqual(len(validate(self.plan)),2)
        for field,value in [("rate",99),("pause_ms",-1),("id","b"),("text"," ")]:
            p=copy.deepcopy(self.plan);p["segments"][0][field]=value
            with self.assertRaises(ValueError):validate(p)
    def test_pcm_offsets(self):
        rows=validate(self.plan)
        parts=[(r,b"\0\0"*SR,[{"text":r["text"],"start":.1,"end":.8}],{}) for r in rows]
        pcm,words,cues,rec=assemble(parts)
        self.assertEqual(len(pcm)//2,52800)
        self.assertAlmostEqual(words[1]["start"],1.3)
        self.assertAlmostEqual(cues[1]["end"],2.0)
        self.assertEqual(rec[1]["pcm_start_frame"],28800)
    def test_reject_bad_boundary(self):
        r=validate(self.plan)[0]
        with self.assertRaises(ValueError):
            assemble([(r,b"\0\0"*SR,[{"text":"错误","start":0,"end":.8}],{})])
    def test_cache_key(self):
        self.assertNotEqual(cache_key("你好",{"rate":"+50%"}),cache_key("你好",{"rate":"+40%"}))
        self.assertNotEqual(cache_key("你好",{"rate":"+50%"}),cache_key("再见",{"rate":"+50%"}))

if __name__=="__main__":unittest.main()
