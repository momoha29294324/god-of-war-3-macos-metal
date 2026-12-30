"""Compile exact local wide AOT source cohort and allow only identical-unit reuse."""
import argparse
from concurrent.futures import ThreadPoolExecutor,as_completed
import hashlib,json
from pathlib import Path
import shutil,subprocess

from air_wide_probe_link import sha

def key_for_source(paths,identity):
    key=hashlib.sha256(json.dumps(identity,sort_keys=True).encode())
    for root in paths:
        for file in sorted(root.rglob("*.h")):
            key.update(file.relative_to(root).as_posix().encode()+b"\0"+file.read_bytes())
    return key.hexdigest()

def reusable(prior,name,source_digest,identity):
    if not prior or prior.get("toolchain")!=identity:return None
    if prior.get("source_pins",{}).get(name)!=source_digest:return None
    return prior.get("object_pins",{}).get(Path(name).with_suffix(".o").name)

def build(profile,includes,reuse=None):
    profile=profile.resolve();expected=json.loads((profile/'receipt.json').read_text())
    sources=expected['aot_source_pins']
    if len(sources)!=37 or expected.get('game_run'):raise ValueError("unsealed wide source set")
    out=profile/'obj';out.mkdir(exist_ok=True)
    clang=subprocess.check_output(['xcrun','--sdk','macosx','-f','clang'],text=True).strip()
    sdk=subprocess.check_output(['xcrun','--sdk','macosx','--show-sdk-path'],text=True).strip()
    flags=[clang,'-target','arm64-apple-macos26.0','-isysroot',sdk,'-O3','-std=gnu11',
       '-fno-strict-aliasing','-ffp-contract=off','-fvisibility=hidden',*('-I'+str(p) for p in includes)]
    identity=key_for_source(includes,[flags,subprocess.check_output([clang,'--version'],text=True)])
    prior=json.loads((reuse/'objects.json').read_text()) if reuse else None
    def one(pair):
        name,digest=pair
        if Path(name).name!=name or not name.startswith('recomp') or not name.endswith('.c'):
            raise ValueError("unexpected translation unit name")
        src=profile/'aot'/name
        if sha(src)!=digest or shutil.disk_usage('/').free<4*2**30:
            raise ValueError("source mismatch or insufficient system headroom")
        obj=out/Path(name).with_suffix('.o').name
        foreign=reusable(prior,name,digest,identity)
        cand=reuse/'obj'/obj.name if reuse else None
        tmp=obj.with_suffix('.partial.o')
        use=bool(foreign and cand.is_file() and sha(cand)==foreign)
        if use:shutil.copyfile(cand,tmp)
        else:subprocess.run([*flags,'-c',str(src),'-o',str(tmp)],check=True)
        tmp.replace(obj)
        return obj.name,sha(obj),use
    result={}; reused=0
    with ThreadPoolExecutor(max_workers=2) as ex:
        for job in as_completed([ex.submit(one,k) for k in sources.items()]):
            n,h,hit=job.result()
            result[n]=h;reused+=hit
            print(f"{len(result)}/37 {n} {'reused' if hit else 'compiled'}",flush=True)
    receipt={"count":len(result),"object_pins":result,"source_pins":sources,
             "toolchain":identity,"flags":flags,"reused":reused,"game_run":False}
    (profile/'objects.json').write_text(json.dumps(receipt,indent=2)+'\n')

if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('--profile',type=Path,required=True)
    a.add_argument('--include',type=Path,action='append',required=True)
    a.add_argument('--reuse',type=Path)
    v=a.parse_args();build(v.profile,v.include,v.reuse)
