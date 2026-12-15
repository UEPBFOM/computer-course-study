"""Publish session-authored lectures for any course profile.

    python <skill>/scripts/publish_course.py <course> 11 12          # selected lectures
    python <skill>/scripts/publish_course.py <course> --batch lec11-14
    python <skill>/scripts/publish_course.py <course> 11 --vault D:/tmp/vault-copy --republish

A lecture whose pipeline-manifest already says "publication: complete" is skipped
unless --republish is given: republishing re-inserts generated managed blocks into
concept notes and indexes, which undoes hand edits made in the Vault since then.
"""
from pathlib import Path
import argparse
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import course_engine as engine


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('course', help='folder name under course-profiles/')
    parser.add_argument('lectures', nargs='*', help='lecture numbers such as 04 11; default: the whole --batch')
    parser.add_argument('--batch', help='batch name from profile.json')
    parser.add_argument('--vault', help='override profile vault path (use a copy to rehearse)')
    parser.add_argument('--workspace', help='override directory holding the study packages')
    parser.add_argument('--republish', action='store_true', help='rebuild lectures that are already published')
    args = parser.parse_args()

    profile = engine.load_profile(args.course, args.vault, args.workspace)
    if args.batch:
        groups = {args.batch: args.lectures or profile['batches'][args.batch]['lectures']}
    elif args.lectures:
        groups = {}
        for num in args.lectures:
            groups.setdefault(engine.batch_for(profile, num), []).append(num)
    else:
        parser.error('give lecture numbers or --batch')
    print(f'vault: {profile["vault"]}', file=sys.stderr)
    for batch, nums in groups.items():
        try:
            publisher = engine.Publisher(profile, batch)
        except engine.PublicationError as exc:
            raise SystemExit(f'error loading batch {batch}: {exc}')
        for num in nums:
            lecture = publisher.lecture_id(num)
            if publisher.published(lecture) and not args.republish:
                print(f'skip {lecture}: already published (pass --republish to rebuild)', file=sys.stderr)
                continue
            try:
                publisher.compile_one(num)
            except engine.PublicationError as exc:
                raise SystemExit(f'error publishing {lecture}: {exc}')


if __name__ == '__main__':
    main()
