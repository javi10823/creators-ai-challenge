#!/bin/sh
# narration audio per scene
set -e
cd "$(dirname "$0")"; mkdir -p audio
python3 - <<'PY'
import json, subprocess
for s in json.load(open('/Users/javierolivieri/projects/creators-ai-challenge/docs/video/script.json')):
    t = s['narration']
    subprocess.run(['say','-v','Samantha','-r','160','-o',f"audio/{s['id']}.aiff",t],check=True)
    subprocess.run(['ffmpeg','-y','-loglevel','error','-i',f"audio/{s['id']}.aiff",'-ar','44100','-ac','1',f"audio/{s['id']}.wav"],check=True)
    d=subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','csv=p=0',f"audio/{s['id']}.wav"]).decode().strip()
    print(s['id'],d)
PY
