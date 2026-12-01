"""Fetch precisely the independently admitted unsigned 0.1.0.1 Chocolatey artifact."""

import argparse
import hashlib
import io
import json
from pathlib import Path
import subprocess
import zipfile

REPOSITORY="branespaceai/branespace"
ROOT=Path(__file__).resolve().parent
NAME="branespace.0.1.0.1.nupkg"
PACK_STEP='Return the independently verified Prague Chocolatey recipe'


def req(ok,why):
    if not ok:raise ValueError(why)


def sha(raw):return hashlib.sha256(raw).hexdigest()


def api(path):
    result=subprocess.run(["gh","api","repos/"+REPOSITORY+"/"+path],capture_output=True,stdin=subprocess.DEVNULL,timeout=90)
    req(result.returncode==0,"GitHub could not confirm the selected private package input.")
    return result.stdout


def admitted_upload(run, job, s):
    req(run["id"]==s["build_run"] and run["head_sha"]==s["build_commit"] and run["path"]==s["build_workflow"] and
        ((run['status']=='in_progress' and run['conclusion'] is None) or (run['status']=='completed' and run['conclusion']=='success')) and run["run_attempt"]==1 and
        run["repository"]["id"]==run["head_repository"]["id"]==1416971183 and run["actor"]["id"]==288442531,
        "The scoped existing Windows evaluation run differs or has failed.")
    req(job['id']==s['build_job_id'] and job['name']=='client' and job['run_id']==run['id'] and job['head_sha']==run['head_sha']
        and job['run_attempt']==1 and job['status'] in ('in_progress','completed') and job['conclusion'] in (None,'success'),
        'The selected private guest-return job differs.')
    steps=[step for step in job['steps'] if step['name']==PACK_STEP]
    req(len(steps)==1 and steps[0]['number']==s['build_step_number'] and steps[0]['status']=='completed' and steps[0]['conclusion']=='success',
        'The dedicated small-package upload step did not finish successfully.')


def download(s):
    run=json.loads(api("actions/runs/"+str(s["build_run"])))
    job=json.loads(api('actions/jobs/'+str(s['build_job_id'])))
    admitted_upload(run,job,s)
    artifact=json.loads(api("actions/artifacts/"+str(s["artifact_id"])))
    req(artifact["id"]==s["artifact_id"] and artifact["name"]==s["artifact_name"]=='windows-unsigned-chocolatey-'+str(s['build_run']) and
        artifact["workflow_run"]["id"]==s["build_run"] and artifact["workflow_run"]["head_sha"]==s["build_commit"] and
        artifact["expired"] is False and artifact["size_in_bytes"]==s["artifact_bytes"] and
        0<s["artifact_bytes"]<=20*1024*1024 and artifact["digest"]=="sha256:"+s["artifact_sha256"],
        "The private unsigned package was not the reviewed workflow artifact.")
    return api("actions/artifacts/"+str(s["artifact_id"])+"/zip")


def capture(raw, s, manifest):
    req(len(raw)==s["artifact_bytes"] and sha(raw)==s["artifact_sha256"],"The private unsigned recipe ZIP differs.")
    req(s["signature_limit"]==1 and sha(manifest)==s["manifest_sha256"] and s["distribution"]["installation_owner"]=="chocolatey" and
        s["distribution"]["origin"]=="https://branespace.ai" and s["distribution"]["track"]=="stable" and s["distribution"]["channel"]=="production" and
        s["distribution"]["version"]=="0.1.0" and s["distribution"]["revision"]==1,"The recipe is not the reviewed production owner or revision.")
    member=s["artifact_member"]
    req(member.split("/")[-1]==NAME and not any(x in ("",".","..") for x in member.split("/")) and "\\" not in member,
        "The exact unsigned package member must be a regular relative path.")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        sibling=member[:-len(NAME)]+'unsigned-recipe.json'
        entries=[x for x in z.infolist() if not x.is_dir()]
        req(len(entries)==2 and {x.filename for x in entries}=={member,sibling} and not any(x.flag_bits&1 for x in entries),
            'The selected artifact must carry exactly the original package and native pack receipt.')
        info=z.getinfo(member);report=z.getinfo(sibling)
        req(info.file_size==s["unsigned_package_bytes"] and 0<info.file_size<=16*1024*1024 and
            report.file_size==s['native_recipe_receipt_bytes'] and 0<report.file_size<=8192,"The selected unsigned package member differs.")
        contents=z.read(info);proof=z.read(report);nr=json.loads(proof)
        req(sha(proof)==s['native_recipe_receipt_sha256'] and nr['scope']=='real-owner' and nr['core']==s['core'] and
            nr['manifest_sha256']==sha(manifest) and nr['source_files']['tools/payload.json']=={'bytes':len(manifest),'sha256':sha(manifest)}
            and nr['package_sha256']==s['unsigned_package_sha256'] and nr['package_bytes']==len(contents),
            'The separate Prague packaging receipt is not for this original native package and guest release.')
    req(len(contents)==s["unsigned_package_bytes"] and sha(contents)==s["unsigned_package_sha256"],
        "The unsigned package does not match independently admitted bytes.")
    with zipfile.ZipFile(io.BytesIO(contents)) as z:
        names=z.namelist()
        req(sorted(names)==sorted(s["unsigned_members"]) and len(names)==8 and len(set(names))==len(names) and
            ".signature.p7s" not in names and all(0<item.file_size<=1024*1024 for item in z.infolist()),
            "The captured unsigned recipe member set differs.")
        for entry in z.infolist():
            actual=sha(z.read(entry));req(actual==s["unsigned_members"][entry.filename] and
                nr['members'][entry.filename]=={'sha256':actual,'bytes':entry.file_size},"A captured unsigned recipe member changed.")
        req(z.read("tools/payload.json")==manifest, "The unsigned recipe carries a different owner manifest.")
    return contents


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--offline-archive",type=Path)
    p.add_argument("--output",type=Path)
    a=p.parse_args()
    s=json.loads((ROOT/"selection.json").read_bytes())
    raw=a.offline_archive.read_bytes() if a.offline_archive else download(s)
    contents=capture(raw,s,(ROOT/"payload.json").read_bytes())
    if a.output:
        a.output.mkdir(exist_ok=False)
        with (a.output/NAME).open("xb") as stream:stream.write(contents)
    print("Matched the independently admitted stable Chocolatey package and every unsigned recipe member.")


if __name__=="__main__":main()
