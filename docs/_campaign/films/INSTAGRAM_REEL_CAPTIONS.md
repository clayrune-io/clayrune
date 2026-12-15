# Suggested Instagram captions

## Waiting for a Yes

I got tired of finding an agent still waiting on a question I could have answered in five seconds. I built Clayrune so I can answer from my phone and let the work continue. Link in bio.

## It Said Done

I've opened a change an agent called done and found it hadn't run the tests. In Clayrune, I can hand the check to a second agent and see what it found. Link in bio.

## The Wall

I was halfway through a build when I hit my quota. I built Clayrune so the next job can go to a different engine, and I can see the allowances in one place. Link in bio.

## Export

Each HTML file has its own portrait stage, burned-in captions, and a local Web Audio score. The illustrations carry forward the original films' phone reply, verification tick, and quota meters. The three openings show those product moments at the start of the cut. Each end card stays up for three seconds.

Render each source with the existing film exporter. For example, run the following from the repository root.

```text
node tools/film-export/export.cjs docs/_campaign/films/promo-waiting-for-yes-reel.html waiting-for-yes-reel.mp4 --width 1080 --height 1920 --fps 30
ffmpeg -ss 0.5 -i waiting-for-yes-reel.mp4 -frames:v 1 -q:v 2 waiting-for-yes-reel-cover.jpg
```
