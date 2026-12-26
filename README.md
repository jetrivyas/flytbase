# Drone Security Analyst Agent

Watches a drone patrol, remembers vehicles and people, raises context-aware alerts with a recommended action, and answers questions with the frames that prove the answer.

## Run it
```bash
pip install -r requirements.txt          # Python 3.11 to 3.14; 3.15 runs without the photo and video detector
python -m data.gen --all
uvicorn api.app:app --port 8000          # open http://localhost:8000
```
`GEMINI_API_KEY` is optional. **Scan a video** in the header runs the agent on your own MP4 or WebM file. Or use Docker: `docker build -t drone . && docker run -p 8000:8000 drone`.

## Check it
```bash
pytest                    # 63 tests
python -m eval.publish    # all benchmarks; updates the dashboard's results tab
```

## Where things are
| Path | What it does |
|---|---|
| `pipeline/` | detector, tracker, video scan, memory, rules, question answering |
| `storage/` | SQLite tables and the frame index |
| `api/` | web API, one private session per visitor |
| `static/` | dashboard and footage |
| `eval/` | benchmarks |
| `tools/build_clips.py` | turns VisDrone clips into the footage patrol |
| `docs/` | report, video script, architecture, experiments, AI log |

## Credits
Footage: VisDrone (Zhu et al., IEEE TPAMI 2021), CC BY-NC 4.0, non-commercial use only. Detector: EdgeFirst YOLO26 weights, AGPL-3.0. Font: Barlow, OFL.
