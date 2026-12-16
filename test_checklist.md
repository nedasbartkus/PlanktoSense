just mock-gaudi: confirm the container opens the camera. This is the only part I couldn't run.
The manual checklist, with real light: dark capture → torch on paper at 30–60 % → band → 450/900 calibration → capture, list, CSV.
Unplug and replug inside 3Docker. If the camera comes back as a different /dev/videoN, the container can't see it: run docker compose restart spectrometer. Find out whether that happens on your laptop.
Persistence in Docker: Store settings, then docker compose restart spectrometer. Settings and calibration should still be there (they live in src/data/config/).
Open the page from another device at http://<laptop-ip>:3000/spectrometer. That's how you'll reach the Rock, and it checks the broker port 9001 from outside.
Close the tab: within about 20 s the status should show idle (camera released). Also try two tabs at once.
Leave it running for 30 minutes or more and watch docker stats for memory growth.
Cross-build for the Rock (arm64) to check OpenCV installs for it before you're there:

docker buildx build --platform linux/arm64 -f docker/python.Dockerfile --build-arg UV_GROUPS=gaudi .
Optional: replay a real recording with GAUDI_REPLAY=…/recording.npz and the gaudi-replay recipe.