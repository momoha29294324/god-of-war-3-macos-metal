import pathlib
import subprocess
import tempfile
import unittest

class GnmProvenance(unittest.TestCase):
    def test_wall_subtract_thread_cpu_and_reject_clock_anomalies(self):
        source=r'''
#include "GnmProvenance.h"
#include <assert.h>
int main(void) {
    G3GnmProvenance p={0};
    g3GnmSample(&p,4,10,20,60,15);
    g3GnmSample(&p,8,60,64,70,6);
    g3GnmSample(&p,8,71,63,73,1);
    g3GnmSample(&p,8,71,72,73,2);
    g3GnmSample(&p,8,0,72,73,1);
    assert(p.count==2 && p.clockDropped==3 && p.bytes==12);
    assert(p.queued==14 && p.wall==46 && p.cpu==21 && p.nonCPU==25);
    assert(p.maxQueued==10 && p.maxWall==40);
}
'''
        ios=pathlib.Path(__file__).resolve().parents[1]/"packaging/ios"
        with tempfile.TemporaryDirectory() as tmp:
            binary=pathlib.Path(tmp)/"gnm"
            subprocess.run(["cc","-std=c11","-Werror","-I",ios,"-x","c","-","-o",binary],input=source,text=True,check=True)
            subprocess.run([binary],check=True)
