# AI Use Log | Satellite Observation Planner

## November 30, 2026

### Planning the project

I asked how to turn my satellite observation idea into a Python project that someone could run locally. The assistant set up a Streamlit prototype, an observer model, a historical ISS example, and offline tests. It also drafted the initial project documents.

I kept the separation between predicting passes and choosing a schedule. That lets me compare two scheduling algorithms on exactly the same observations, even when the orbital data changes.

## December 6, 2026

### Building the prediction and scheduling pipeline

I asked for help implementing the project plan, from loading real orbital data through exporting a schedule. I wrote the core dynamic programming (DP) recurrence and the scheduling code for weighted interval DP, earliest-finish greedy, and exhaustive search.  The assistant helped implement the Skyfield predictions, connect the schedulers to Streamlit, and add tests and CSV export.

I kept exhaustive search as a check on small inputs. It enumerates subsets and checks their intervals in start-time order, so it can catch a mistake in the DP predecessor search. I also kept the original 18-record station snapshot for a repeatable command-line example. Both algorithms select all four eligible intervals in that example, so it cannot illustrate the trade-off between their objectives.

### Starting the app from VS Code

I asked which Python file I should open before pressing F5. The assistant configured VS Code to launch Streamlit with `app.py` as the entry point. I kept that configuration so the launch command works even when I am editing a test or another module.

### Reducing the project structure

I asked the assistant to simplify the submission. It consolidated the code into six Python modules and moved the virtual environment outside the project. I kept separate modules for prediction and scheduling so the scheduler tests can run without loading an ephemeris or starting the web app.

## December 6–15, 2026

### Expanding the catalog and guiding the user

I asked why the first version offered only 18 targets and how to add more. The assistant expanded the web catalog to four CelesTrak groups. I kept one record per NORAD ID with all matching group labels because the same satellite can appear in several groups.

I also asked to replace the separate tabs with four steps. Users choose targets, optionally change priorities, set a location and time, and then see the schedule. I wanted an empty search to show every matching target and a new search to preserve earlier selections.

## December 15, 2026

### Background and city selection

I asked for a dark background and a globe with selectable cities. The assistant generated [the background](static/orbital-night.png) with an image generator and built the globe using a local [NASA Blue Marble texture](https://assets.science.nasa.gov/content/dam/science/esd/eo/images/bmng/bmng-topography-bathymetry/july/world.topo.bathy.200407.3x5400x2700.jpg). I asked for preset cities and kept the resulting list of 34 so users could plan an observation without looking up coordinates.

### Visualizing a pass

I asked for a 3D view of the satellite's path. The assistant converted sampled azimuth, elevation, and distance into positions east, north, and up from the observer. After seeing two viewing modes, I kept only the actual-distance view so the plot and distance reading use the same scale.

### Adding English

I asked the assistant to write the English interface text and add a language selector while preserving Simplified Chinese. I kept the same city and algorithm identifiers in both languages so switching languages preserves the plan.

## December 16, 2026

### Improving robustness

Once the core features were working, I asked the assistant to make the planner more robust. It strengthened input validation and error handling so the planner rejects invalid orbital data, preserves existing snapshots when a download fails, and reports prediction failures without scheduling the affected passes. I kept these safeguards so users can still rely on the local data and see when a prediction is unavailable.

### Packaging and language defaults

I asked the assistant to move the five pinned dependencies into the README installation command and remove the separate requirements file. This gives someone setting up the project one place to check versions and copy the command. I also asked for English to be the default for the course demonstration and kept Chinese as an option.

## December 16–17, 2026

### Explaining the scheduling decision

For DP, I sort by finish time. For each interval, I compare skipping it with taking its priority plus the best score available before it starts. `bisect_right` includes a previous interval that ends exactly at the new start time. On a tie, the code skips the current interval.

I chose the Ann Arbor example for the [README](README.md) because the algorithms disagree. SPACEMOBILE-004 overlaps both other passes. DP takes it for 9 points. Greedy takes COSMOS 2278 and SZ-21 MODULE for two observations worth 4 points combined.

### Connecting the specification to a test

I kept the explicit failure conditions in the specification and the corresponding [scheduling test](tests/test_scheduling.py). It checks 120 seeded cases for optimality, overlaps, duplicates, and intervals absent from the input. A correct score alone could hide an invalid schedule.

### Preparing the demonstration

I asked the assistant to draft and translate a video script and create a diagram of the visibility checks. I asked for a new opening that explains what the planner does and for both data sources to be introduced together before the visibility checks. CelesTrak supplies orbital elements for SGP4. JPL's DE421 ephemeris provides the Sun's position relative to Earth.

I kept the observer's location in the explanation because it determines the local horizon. With the defaults, the satellite must be at least 20° above that horizon, the Sun at least 6° below it, and the satellite still in sunlight.

## December 17, 2026

### Final review

I asked the assistant to remove rehearsal materials, unused snapshots, and caches. I kept the data needed for offline replay and tests so the project can be checked without downloading new files.

I asked the assistant to summarize our previous conversations in this AI use log.
