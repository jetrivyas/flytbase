# My thinking BEFORE I prompt (write this yourself, 10 minutes, no AI)

This is the process segment of your video and the first thing a reviewer checks for judgment. Short, specific, in your own words. Bullet fragments are fine.

1. Who is the property owner and what do they actually lose sleep over? (Not "security". Be specific: theft after hours, a gate left open, a delivery they did not expect...)
2. Why is this an AGENT and not a script that greps frame text? What does it decide, remember, or do that a script would not?
3. Where does context live across a whole day of video, and what happens when the day is 100x longer?
4. What will be the hardest technical part, and how will I know it works?
5. What am I choosing NOT to build tonight, and why?
6. Which idea makes my version different? Pick one or two from below, or invent your own.
   - Context-sensitive severity: same behaviour, different risk by time, zone and familiarity.
   - Entity memory with visit segmentation ("entered twice today") and look-alike handling.
   - A labelled adversarial scenario suite and an experiment table (what I tried, what won).
   - Telemetry vs video cross-checking: sensor disagreement as an alert.
   - Closing the loop: the agent recommends drone tasks ("reposition to garage for a closer look").
7. How will I prove it works to someone who never sees my code?
8. What is my biggest worry about this submission?

# Drone Security Analyst Agent — Design Process

## 1. Who is the property owner and what do they actually lose sleep over?

I am designing this agent for a property owner or facility manager responsible for monitoring a large residential, commercial, or industrial property.

Their primary concerns are:
- Unauthorized entry or theft during restricted hours.
- Suspicious activity, loitering, or unexpected gatherings.
- Safety hazards and unusual events around the property.
- Expected daytime deliveries vs unexpected after-hours vehicles or loitering.
- Unknown people or vehicles repeatedly entering the property.
- Vehicles entering or leaving without a clear reason.
- Not knowing whether a person or vehicle has visited the property before.

The agent aims to provide continuous situational awareness without requiring the owner to manually monitor video footage throughout the day.

## 2. Why is this an AGENT and not a script that greps frame text?

A simple script can detect predefined keywords or match basic rules, but my agent maintains context across multiple frames and events.

The agent:
- Combines drone telemetry with video observations.
- Identifies and tracks people, vehicles, activities, and their associated context.
- Maintains entity memory to determine whether a person or vehicle is familiar or has visited previously.
- Segments visits and identifies repeated appearances throughout the day.
- Evaluates events using time, location, activity, and historical context.
- Determines whether an event requires an alert, further observation, or no action.
- Distinguishes benign daytime delivery activity (e.g., delivery uniform at noon) from after-hours threats.
- Answers follow-up questions using indexed events and stored observations.

The agent is not just detecting objects; it is reasoning over the property's activity history to make more informed security decisions.

## 3. Where does context live across a whole day of video, and what happens when the day is 100x longer?

Context is maintained through a structured event store and a frame-by-frame index.

Each observation contains:
- Timestamp.
- Frame ID.
- Drone telemetry, including position and altitude.
- Observed objects and their attributes.
- Object location or property zone.
- Activity or event description.
- Entity identifier, when available.
- Alert status and severity.

I use persistent storage to maintain the event history and enable queries by time, object, vehicle, person, or event type.

For longer monitoring periods, I would move toward:
- Batch processing and streaming ingestion.
- Time-based database partitioning.
- Vector indexing (e.g., pgvector) on top of the prototype's SQLite FTS5 + synonym index.
- Entity-level memory instead of keeping every frame in active context.
- Periodic summaries of property activity.
- Retrieval of relevant historical events only when needed.

This allows the agent to reason over a long monitoring period without passing the entire day's video or event history to the model repeatedly.

## 4. What will be the hardest technical part, and how will I know it works?

The hardest technical challenge is maintaining reliable context across observations while avoiding false alerts.

For example, the agent should not classify a familiar delivery vehicle as suspicious simply because it appears at the property multiple times. Similarly, an unfamiliar person during daytime business hours should not automatically receive the same severity as someone loitering near a restricted gate at midnight.

I will validate the system using predefined test scenarios covering:
- Theft or unauthorized entry.
- Suspicious loitering.
- Safety hazards.
- Daytime delivery loiter vs midnight intruder (context-sensitive severity).
- Repeated visits by the same person or vehicle.
- Vehicle identification by type, color, and available attributes.
- Telemetry and video inconsistencies.

I will measure event detection accuracy, alert precision, entity matching accuracy, and whether the agent produces the expected output for each scenario.

## 5. What am I choosing NOT to build tonight, and why?

I am prioritizing a functional and demonstrable prototype over a production-grade drone security platform.

I am not building:
- Real drone flight control or autonomous physical movement.
- A full-scale multi-drone orchestration system.
- Production-grade biometric facial recognition.
- A complete enterprise authentication and access-control system.
- Real-time processing of continuous high-resolution video at production scale.
- Fully autonomous security actions without human approval.
- Expected-vs-actual delivery completion reconciliation (completed vs pending) — deferred to next steps.

These features introduce additional complexity, safety concerns, and infrastructure requirements.

My focus is to demonstrate the core intelligence: observing, remembering, reasoning, indexing, and alerting.

## 6. Which idea makes my version different?

I am focusing on two differentiating features.

### A. Entity Memory with Visit Segmentation

The agent maintains a history of people and vehicles observed throughout the day.

For example:

"A blue Ford F150 entered the property twice today (09:00 and 14:30) and was spotted near the garage."

The system maintains:
- Vehicle type and color.
- Available make and model attributes.
- First and last observed timestamps.
- Visit count.
- Associated property zones.
- Previous activity.
- Familiarity status.

For people, the system uses non-biometric identifiers or track IDs where possible. Familiarity is based on observed history rather than claiming verified identity.

### B. Context-Sensitive Severity

The agent evaluates the risk of an event using multiple contextual factors.

For example:
- A person near the main gate during working hours may be normal.
- A person loitering near the main gate at midnight may require an immediate alert.
- A familiar delivery vehicle arriving during its expected window may be low risk.
- An unexpected vehicle repeatedly entering a restricted zone may be high risk.

This approach makes alerts more meaningful than simple object detection.

## 7. How will I prove it works to someone who never sees my code?

I will demonstrate the prototype through a deployed dashboard and a narrated walkthrough.

The dashboard will show:
- Simulated drone telemetry.
- Video frame descriptions and observations.
- Detected people, vehicles, and activities.
- Historical entity information.
- Context-sensitive alert explanations and recommended actions.
- Security and safety alerts with severity.
- Searchable and indexed frames.
- Follow-up questions about the monitored property.

I will use repeatable scenarios with known expected results and compare the agent's outputs against them.

The walkthrough will include both normal activity and adversarial scenarios, such as unexpected nighttime entry, repeated vehicle visits, look-alike vehicles, and sensor conflicts.

This will allow the reviewer to evaluate the system's behavior without needing to inspect the source code.

## 8. What is my biggest worry about this submission?

My biggest concern is balancing meaningful agentic reasoning with reliable and explainable outputs.

A system that generates impressive descriptions but incorrectly classifies events or raises excessive alerts is not useful for security monitoring.

I also recognize that simulated text-based frames cannot fully demonstrate the challenges of real-world video, such as occlusion, lighting changes, and imperfect object recognition.

To address this, I am prioritizing structured observations, explicit rules, persistent context, repeatable tests, and transparent alert explanations.

My goal is not to claim production-level accuracy from a prototype, but to demonstrate a solid architecture and a credible foundation for a real drone security analyst.

