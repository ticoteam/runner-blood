"""Synthetic Tico and Pi for cloud_image.py, inside a loopback-only network."""

import tempfile
from pathlib import Path
from unittest.mock import patch

import real_os


class ImageHub(real_os.Bench):
    enrolled = 0
    claims = 0

    def answer(self, path, body, token):
        if path == "/healthz":
            return 200, {"environment_id": "fixture"}
        if path == "runners/enroll":
            assert not token and body["code"] == "test-once" and body["label"] == "Image trial"
            self.enrolled += 1
            assert self.enrolled == 1, "the same home volume should never enroll again"
            # Like the real hub, leave runner-local options to the runner.
            return 200, dict(runner_id="live-1", token=real_os.RUNNER_TOKEN, operator="Image trial")
        if path == "jobs/claim":
            self.claims += 1
        return super().answer(path, body, token)


def main():
    with tempfile.TemporaryDirectory() as root, patch.object(real_os, "built_stray", return_value="/bin/true"):
        hub = ImageHub("/usr/local/bin/tico-runner", Path(root))
        try:
            print(hub.url, flush=True)
            hub.wait(lambda: hub.beats, 90, "a heartbeat after enrollment")
            assert hub.enrolled == 1 and not hub.errors, hub.errors
            hub.wait(lambda: hub.claims, 30, "automatic claims after enrollment")
            print("ENROLLED", flush=True)
            hub.wait(Path("/tmp/restart").is_file, 120, "first runner to exit")
            print("FIRST_CLAIMS", hub.claims, flush=True)
            count = len(hub.beats)
            attempt = hub.send("identity", leave=True)
            print("READY", flush=True)
            done = hub.ended(attempt, limit=120)
            assert done["outcome"] == "completed" and hub.started == [attempt], (done, hub.started)
            assert not hub.given[attempt] and hub.enrolled == 1
            hub.wait(lambda: len(hub.beats) > count, 30, "a heartbeat after restart")
            assert not hub.errors, hub.errors
            print("COMPLETED", flush=True)
            hub.wait(Path("/tmp/stopped").is_file, 120, "second runner to exit")
            assert not hub.errors and hub.enrolled == 1 and hub.started == [attempt], hub.errors
        except Exception:
            hub.explain()
            raise
        finally:
            hub.close()


if __name__ == "__main__":
    main()
