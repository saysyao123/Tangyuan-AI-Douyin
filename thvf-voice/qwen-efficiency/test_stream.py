import unittest,struct,io,wave
from benchmark import splitwav,SR
class StreamTest(unittest.TestCase):
    def test_live(self):
        h=struct.pack("<4sI4s4sIHHIIHH4sI",b"RIFF",0x7fffffff,b"WAVE",b"fmt ",16,1,1,SR,SR*2,2,16,b"data",0x7fffffff)
        a=b"\x01\x02"*24000;b=b"\x03\x04"*48000
        self.assertEqual(splitwav(h+a+h+b),[a,b])
        self.assertEqual(splitwav(h+a),[a])
        with self.assertRaises(AssertionError):splitwav(h+a+h)
    def test_file(self):
        a=b"\x01\x02"*24000;f=io.BytesIO()
        with wave.open(f,"wb") as w:w.setparams((1,2,SR,0,"NONE","not compressed"));w.writeframes(a)
        self.assertEqual(splitwav(f.getvalue()),[a])
if __name__=="__main__":unittest.main()
