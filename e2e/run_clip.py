"""Push one clip through the pipeline and print its status events as JSON lines.

Used for the manual checks that need the host's Docker CLI (killing a worker mid-encode)
and for timing runs:
    docker compose --profile test run --rm e2e python -m e2e.run_clip /samples/bbb-120s.mp4
"""

import argparse
import logging
import sys
from pathlib import Path

from e2e import pipeline
from shared.contracts.messages import JobStatus

log = logging.getLogger("run_clip")
DEFAULT_TIMEOUT_S = 3600


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clip", type=Path)
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S)
    parser.add_argument("--keep", action="store_true", help="leave raw and HLS objects")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    for noisy in ("pika", "botocore", "boto3", "s3transfer", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    job = pipeline.new_job()
    pipeline.upload_raw(job, args.clip)
    pipeline.publish(job)
    log.info("published video_id=%s clip=%s", job.video_id, args.clip.name)
    try:
        events = pipeline.wait_for_status(job.video_id, JobStatus.COMPLETED, args.timeout)
        for event in events:
            log.info(event.model_dump_json())
    finally:
        if not args.keep:
            pipeline.cleanup(job)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
