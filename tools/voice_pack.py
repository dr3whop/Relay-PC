"""Install an optional CPU voice pack separately from Relay and its offline kit."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from urllib.request import urlopen

NAME = "kokoro-int8-multi-lang-v1_0"
FILES = (
    ("https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/"+NAME+".tar.bz2",
     132353410, "72c347230107ef8a31098ec4d468a605244beef5f1ed00db97efa13518800653"),
    ("https://files.pythonhosted.org/packages/3a/a0/496e2d83b04c884fe992bcccce93fc586b11769de85df724111fac96cfec/sherpa_onnx-2.0.4-cp312-cp312-win_amd64.whl",
     2838263,"ede4c032ce527c953138c226e91228ed987c790987b7ac8c11b37da37ef66779"),
    ("https://files.pythonhosted.org/packages/17/1c/c257f40d17c228c627961f7d65fbb2aa4397c7393cb6779b99eeb32f9947/sherpa_onnx_core-2.0.4-py3-none-win_amd64.whl",
     18346926,"c4ae7a06bedc35b52f1278c2dbddd5d33758ae0573a11357bcf87577c8502574"),
)


def download(root, url, size, digest):
    target = root/url.rsplit("/",1)[-1]
    total = 0
    result = sha256()
    print("Checking",target.name,flush=True)
    with urlopen(url,timeout=40) as remote, target.open("xb") as out:
        if remote.status!=200 or not remote.geturl().startswith("https://"):
            raise ValueError("Unexpected voice pack response")
        while chunk:=remote.read(1024*1024):
            total+=len(chunk)
            if total>size:
                raise ValueError("Unexpected download size")
            result.update(chunk)
            out.write(chunk)
    if total!=size or result.hexdigest()!=digest:
        raise ValueError("Voice pack integrity check failed")
    return target


def install(target):
    if os.name!="nt" or sys.version_info[:2]!=(3,12) or sys.maxsize<=2**32:
        raise ValueError("Use Relay's 64-bit Python 3.12 environment on Windows.")
    if os.getenv("RELAY_OFFLINE")=="1":
        raise ValueError("Voice pack setup requires the regular profile.")
    if target.exists():
        raise ValueError("This voice pack already exists. Check it before changing the installed copy.")
    target.parent.mkdir(parents=True,exist_ok=True)
    if shutil.disk_usage(target.parent).free<1024**3:
        raise ValueError("Free at least 1 GB on the voice pack drive.")
    with TemporaryDirectory(dir=target.parent,prefix="pack-") as temp:
        folder=Path(temp)
        archive,*wheels=[download(folder,*spec) for spec in FILES]
        pack=folder/"pack"
        pack.mkdir()
        with tarfile.open(archive,mode="r:bz2") as tf:
            for item in tf:
                if not (item.isfile() or item.isdir()) or not item.name.split("/")[0]==NAME:
                    raise ValueError("Unexpected model layout")
                tf.extract(item,path=pack,filter="data")
        subprocess.run([sys.executable,"-I","-B","-m","pip","--isolated","install",
                        "--disable-pip-version-check","--no-index","--no-deps","--no-compile",
                        "--no-cache-dir","--target",str(pack/"runtime"),*map(str,wheels)],check=True)
        (pack/"version").write_text("kokoro-1.0-sherpa-2.0.4",encoding="ascii")
        pack.rename(target)
        print("Local voice pack prepared.")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install",action="store_true",required=True)
    parser.add_argument("--stage",type=Path,help="Prepare a separate copy in an unused directory.")
    args=parser.parse_args()
    install(args.stage or Path(os.environ["LOCALAPPDATA"])/"RelayDevelopment"/"Voices"/"kokoro-1")
