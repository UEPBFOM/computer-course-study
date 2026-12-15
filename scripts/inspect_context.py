"""Read prepared source metadata and the cue windows around chosen figures (no network).

    python <skill>/scripts/inspect_context.py <course> frames 15 16
    python <skill>/scripts/inspect_context.py <course> cues 15 16

`frames` lists every sampled frame index so a specs file can pick `figures`;
`cues` prints the original text around each chosen figure, keyed exactly like the
caption-corrections file, so the reviewed Chinese can be written next to it.
"""
from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import course_engine as engine


def main():
    if len(sys.argv) < 4 or sys.argv[2] not in ('frames', 'cues'):
        raise SystemExit('usage: inspect_context.py <course> frames|cues <lecture> [<lecture> ...]')
    course, mode, *nums = sys.argv[1:]
    profile = engine.load_profile(course)
    for n in nums:
        lecture = profile['lecture_id'].format(num=n)
        src = profile['workspace']/profile['study_dir'].format(course=profile['course'], lecture=lecture)
        m = engine.read_json(src/'manifest.json')
        if mode == 'frames':
            print(n,[(v['segment'],v['duration_seconds']) for v in m['videos']])
            for i,f in enumerate(m['visual_evidence']['frames']):print(i,f['segment'],f['seconds'],f['path'])
        elif mode == 'cues':
            P = engine.Publisher(profile, engine.batch_for(profile, n))
            selected = {}
            for i in P.SPECS[n]['figures']:
                f = m['visual_evidence']['frames'][i];seg = f['segment']
                cues = engine.read_json(src/'subtitles'/f'{engine.subtitle_prefix(lecture, seg)}-bilingual.json')['cues']
                pos = P.OBS.choose_cue(cues,f['seconds'])
                for j in [max(0,pos-1),pos,min(len(cues)-1,pos+1)]:
                    c = cues[j];selected[f'{seg}|{float(c["start"])}'] = c['text']
            print(json.dumps(selected,ensure_ascii=False,indent=2))
        else:
            raise SystemExit('mode must be frames or cues')


if __name__ == '__main__':
    main()
