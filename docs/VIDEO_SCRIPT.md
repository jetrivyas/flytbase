# Video script (target 6:30, limit 8:00, voiceover required)

Say it in your own words. Rehearse once with the live site already open, because the free host can take a while to wake.

| Time | On screen | What to say |
|---|---|---|
| 0:00 | Dashboard, real footage playing | "This is a drone security analyst. It watches a patrol, remembers what it saw, and tells the owner only what needs action." |
| 0:20 | `docs/00_MY_THINKING.md` | The problem as you saw it before prompting: false alarms and forgotten context. Which two ideas you chose. |
| 0:50 | `docs/PROMPT_LOG.md` | How you worked with AI: Antigravity for the first version, Claude Code for the second. One thing you rejected. |
| 1:20 | Test it yourself: "Person walking through the car park." | One AI mistake: this was logged as a car until a test exposed it. |
| 1:40 | Real footage, click the gate alert, then Show first frame | "Eight trucks are standing at the gate. Yellow boxes are the evidence. It says what to do and why it is not HIGH." |
| 2:30 | Scenario: Midnight loiterer | Loitering crosses midnight, severity rises to CRITICAL, one alert and not four. |
| 3:10 | Scenario: the noon delivery | Same behaviour, different context, no high alert. This is the core of the agent. |
| 3:40 | Ask: "Show all truck events at the main gate", then "What about the car park?" | The follow-up remembers trucks. Click a cited frame. |
| 4:20 | Scan a video: a short clip of your own, then change its start time to 00:01 | Detection, tracking, memory and rules run live on footage the agent has never seen. The same video raises different alerts at midnight. Record the scan beforehand in case the free host is slow. |
| 4:55 | Rules and results tab | Drone movement: 323 identity errors down to 48. Alerts: 50 down to 3. Say why homography suits a drone. |
| 5:40 | Scenario: Full 24 hours | 2,120 frames. What breaks first at 100 drones, and the first fix. |
| 6:05 | Back to the footage | Two honest limits: people are hard to detect from height; colours are sometimes wrong. Next: visual re-identification. |

## Questions to be ready for
1. **Why not let an LLM decide alerts?** Same input must give the same alert, and each alert must be explainable.
2. **What is a homography?** The 3x3 matrix mapping one view of a flat ground to another. It removes the drone's own movement before matching boxes.
3. **Why is precision 0.83?** Most extra alerts are after-hours presence raised beside loitering, which the answer key does not list. The key was not edited to improve the score.
4. **What is simulated?** The site, zones, times and telemetry. The video and detections are real.
5. **What if Gemini is down?** Everything still works; Gemini only describes uploads and rewords answers.
