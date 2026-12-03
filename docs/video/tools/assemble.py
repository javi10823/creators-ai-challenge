import glob, json, subprocess

times = json.load(open("times.json"))
script = json.load(open("/Users/javierolivieri/projects/creators-ai-challenge/docs/video/script.json"))
webm = glob.glob("rec/*.webm")[0]

inputs = ["-i", webm]
filters = []
labels = []
for i, s in enumerate(script):
    inputs += ["-i", f"audio/{s['id']}.wav"]
    ms = int(times[s["id"]] * 1000)
    filters.append(f"[{i + 1}:a]adelay={ms}|{ms}[a{i}]")
    labels.append(f"[a{i}]")
filters.append("".join(labels) + f"amix=inputs={len(script)}:normalize=0[aout]")

cmd = ["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", ";".join(filters),
       "-map", "0:v", "-map", "[aout]", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20",
       "-r", "30", "-c:a", "aac", "-b:a", "160k", "-shortest", "demo.mp4"]
subprocess.run(cmd, check=True)
print(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration,size", "-of", "csv=p=0", "demo.mp4"]).decode())
