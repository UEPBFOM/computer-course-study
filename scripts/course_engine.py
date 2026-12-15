"""Course-agnostic publication engine for session-authored lecture analyses.

Everything course-specific (names, paths, wording, batch quirks, lecture specs and
caption corrections) lives in the learner's workspace under course-profiles/<course>/.
This module only knows how to turn a prepared study package plus a profile batch into
Vault notes.

Profile layers, later wins: <skill>/profiles/_defaults, <workspace>/course-profiles/_defaults,
<workspace>/course-profiles/<course>/profile.json, then the untracked profile.local.json.

No remote AI calls, media acquisition, or translation reruns.
"""
from pathlib import Path
import argparse
import copy
import datetime as dt
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys

SCRIPTS = Path(__file__).resolve().parent
SKILL_PROFILES = SCRIPTS.parent/'profiles'


def find_profiles():
    """$COURSE_PROFILES, else the nearest course-profiles/ at or above the current directory."""
    if os.environ.get('COURSE_PROFILES'):
        return Path(os.environ['COURSE_PROFILES']).resolve()
    for folder in [Path.cwd(), *Path.cwd().parents]:
        if (folder/'course-profiles').is_dir():
            return folder/'course-profiles'
    raise SystemExit('No course-profiles/ found; run from the study workspace or set COURSE_PROFILES.')


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')


def merge(base, extra):
    result = copy.deepcopy(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge(result[key], value)
        else:
            result[key] = value
    return result


def load_profile(course, vault=None, workspace=None, profiles=None):
    profiles = Path(profiles) if profiles else find_profiles()
    folder = profiles/course
    if not (folder/'profile.json').exists():
        raise SystemExit(f'No profile at {folder/"profile.json"}; copy {SKILL_PROFILES/"_new-course"} first.')
    profile = read_json(SKILL_PROFILES/'_defaults'/'profile.json')
    for path in [profiles/'_defaults'/'profile.json', folder/'profile.json', folder/'profile.local.json']:
        if path.exists():
            profile = merge(profile, read_json(path))
    paths = profile['paths']
    if vault:
        paths['vault'] = str(vault)
    if workspace:
        paths['workspace'] = str(workspace)
    profile['folder'] = folder
    profile['workspace'] = (profiles.parent/paths['workspace']).resolve()
    profile['vault'] = Path(paths['vault'])
    profile['skill_scripts'] = Path(paths.get('skill_scripts') or SCRIPTS)
    return profile


class PublicationError(RuntimeError):
    """A profile, spec or prepared package failed a publication check."""


def require(condition, message):
    """Explicit check that, unlike assert, survives `python -O`."""
    if not condition:
        raise PublicationError(message)


def segment_minor(segment):
    """'02.3' -> '3'; a lecture published as one video ('02') counts as clip 1."""
    return segment.split('.', 1)[1] if '.' in segment else '1'


def subtitle_prefix(lecture, segment):
    return f'{lecture}-{segment_minor(segment)}'


def timestamp_url(url, seconds):
    separator = '&' if '?' in url else '?'
    return f'{url}{separator}t={int(seconds)}s'


CITATION_RE = re.compile(r'\[(\d{1,3}(?:\.\d+)?) (\d{2}):(\d{2}):(\d{2})\](?!\()')


def stamp(seconds):
    n = int(round(seconds))
    return f'{n//3600:02d}:{n//60%60:02d}:{n%60:02d}'


SPEC_STRING_LIST_FIELDS = (
    'review', 'objectives', 'map', 'arguments', 'misconceptions', 'anchors', 'transfer'
)
SPEC_REQUIRED_FIELDS = (
    'title', *SPEC_STRING_LIST_FIELDS, 'chapters', 'omissions', 'questions', 'concepts', 'figures'
)


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_specs(data, source='<specs>'):
    """Validate and normalize a batch specs mapping loaded from JSON (converts figure keys to int)."""
    require(isinstance(data, dict), f'{source}: top-level specs value must be a JSON object')
    normalized = {}
    for lecture_num, raw in data.items():
        if str(lecture_num).startswith('_'):
            continue
        loc = f'{source}[{lecture_num!r}]'
        require(isinstance(raw, dict), f'{loc}: lecture spec must be a JSON object')
        missing = [field for field in SPEC_REQUIRED_FIELDS if field not in raw]
        require(not missing, f'{loc}: missing required field(s): {", ".join(missing)}')
        require(isinstance(raw['title'], str) and raw['title'].strip(), f'{loc}.title must be a non-empty string')
        for field in SPEC_STRING_LIST_FIELDS:
            items = raw[field]
            require(isinstance(items, list) and all(isinstance(x, str) for x in items),
                    f'{loc}.{field} must be a list of strings')
        chapters = raw['chapters']
        require(isinstance(chapters, list), f'{loc}.chapters must be a list')
        for idx, item in enumerate(chapters):
            require(isinstance(item, (list, tuple)) and len(item) == 4
                    and isinstance(item[0], str) and _is_number(item[1])
                    and isinstance(item[2], str) and isinstance(item[3], str),
                    f'{loc}.chapters[{idx}] must be [segment, start_seconds, role, kind]')
        omissions = raw['omissions']
        require(isinstance(omissions, list), f'{loc}.omissions must be a list')
        for idx, item in enumerate(omissions):
            require(isinstance(item, (list, tuple)) and len(item) == 3
                    and isinstance(item[0], str) and _is_number(item[1]) and isinstance(item[2], str),
                    f'{loc}.omissions[{idx}] must be [segment, seconds, reason]')
        questions = raw['questions']
        require(isinstance(questions, list), f'{loc}.questions must be a list')
        for idx, item in enumerate(questions):
            require(isinstance(item, (list, tuple)) and len(item) == 2
                    and isinstance(item[0], str) and isinstance(item[1], str),
                    f'{loc}.questions[{idx}] must be [question, answer]')
        concepts = raw['concepts']
        require(isinstance(concepts, list), f'{loc}.concepts must be a list')
        for idx, concept in enumerate(concepts):
            cloc = f'{loc}.concepts[{idx}]'
            require(isinstance(concept, dict), f'{cloc} must be an object')
            for key in ('term', 'id', 'brief_definition', 'mechanism', 'analogy', 'misconception'):
                require(isinstance(concept.get(key), str) and concept[key].strip(),
                        f'{cloc}.{key} must be a non-empty string')
            ev = concept.get('evidence')
            require(isinstance(ev, list) and len(ev) > 0, f'{cloc}.evidence must be a non-empty list')
            for eidx, eitem in enumerate(ev):
                require(isinstance(eitem, dict) and isinstance(eitem.get('segment'), str)
                        and _is_number(eitem.get('seconds')),
                        f'{cloc}.evidence[{eidx}] must have string segment and numeric seconds')
            prereqs = concept.get('prerequisite_ids', [])
            require(isinstance(prereqs, list) and all(isinstance(p, str) for p in prereqs),
                    f'{cloc}.prerequisite_ids must be a list of strings')
        figures_raw = raw['figures']
        require(isinstance(figures_raw, dict), f'{loc}.figures must be an object keyed by frame index')
        figures = {}
        for fkey, fval in figures_raw.items():
            try:
                fidx = int(fkey)
            except (TypeError, ValueError):
                raise PublicationError(f'{loc}.figures key {fkey!r} must be a non-negative integer frame index')
            require(fidx >= 0, f'{loc}.figures key {fkey!r} must be a non-negative integer frame index')
            require(isinstance(fval, (list, tuple)) and len(fval) == 3 and all(isinstance(x, str) for x in fval),
                    f'{loc}.figures[{fkey!r}] must be [title, visible, why]')
            figures[fidx] = tuple(fval)
        spec = copy.deepcopy(raw)
        spec['figures'] = figures
        for concept in spec['concepts']:
            concept.setdefault('importance', 'core')
            concept.setdefault('prerequisite_ids', [])
            concept.setdefault('why_it_matters', concept['mechanism'])
        normalized[str(lecture_num)] = spec
    return normalized


def load_specs(path):
    """Load and validate a batch specs JSON file; reject executable Python spec files."""
    path = Path(path)
    require(path.suffix.lower() == '.json',
            f'Specs must be a JSON file, got {path.name!r}; executing Python spec files is disabled for safety. '
            'Convert SPECS to JSON and update batches.<batch>.specs in profile.json.')
    require(path.is_file(), f'Specs file not found: {path}')
    try:
        data = read_json(path)
    except json.JSONDecodeError as exc:
        raise PublicationError(f'{path}: invalid JSON: {exc}') from exc
    return validate_specs(data, str(path))


_VAULT_MODULE = None


def managed(existing, name, block):
    """Delegate to build_obsidian_vault.upsert_managed_block to keep one managed-block implementation."""
    global _VAULT_MODULE
    if _VAULT_MODULE is None:
        _VAULT_MODULE = load('course_engine_vault_helper', SCRIPTS/'build_obsidian_vault.py')
    return _VAULT_MODULE.upsert_managed_block(existing, name, block)


def parse_corrections(raw, source='<corrections>'):
    """Parse caption-corrections mapping, skipping '_' comment keys and validating 'segment|start' keys."""
    require(isinstance(raw, dict), f'{source}: corrections must be a JSON object')
    parsed = {}
    for key, value in raw.items():
        if str(key).startswith('_'):
            continue
        require(isinstance(key, str) and '|' in key,
                f'{source}: correction key {key!r} must have the form "segment|start_seconds"')
        seg, raw_start = key.split('|', 1)
        try:
            start = float(raw_start)
        except ValueError as exc:
            raise PublicationError(f'{source}: correction key {key!r} has non-numeric start time') from exc
        require(isinstance(value, str), f'{source}: correction value for {key!r} must be a string')
        parsed[(seg, start)] = value
    return parsed


class Publisher:
    """One profile batch: its specs, caption corrections and Vault hooks."""

    read_json = staticmethod(read_json)
    write_json = staticmethod(write_json)

    def __init__(self, profile, batch):
        self.profile = profile
        self.course = profile['course']
        self.style = profile['style']
        self.batch_name = batch
        self.batch = merge(profile['batch_defaults'], profile['batches'][batch])
        self.ROOT = profile['workspace']
        self.VAULT = profile['vault']
        tag = re.sub(r'\W', '_', f'{profile["id"]}_{batch}')
        self.PIPE = load(f'session_pipeline_{tag}', profile['skill_scripts']/'study_course.py')
        self.OBS = load(f'session_vault_{tag}', profile['skill_scripts']/'build_obsidian_vault.py')
        self.SPECS = load_specs(profile['folder']/self.batch['specs'])
        corrections_path = profile['folder']/self.batch['corrections']
        self.CORRECTIONS = read_json(corrections_path)
        self._PARSED_CORRECTIONS = parse_corrections(self.CORRECTIONS, str(corrections_path))

    def lecture_id(self, num):
        return self.profile['lecture_id'].format(num=num)

    def study_dir(self, lecture):
        return self.ROOT/self.profile['study_dir'].format(course=self.course, lecture=lecture)

    def refine_selected_cues(self, source, lecture, segments):
        result = {}
        for segment in segments:
            seg = segment['id']
            prefix = subtitle_prefix(lecture, seg)
            path = source/'subtitles'/f'{prefix}-bilingual.json'
            payload = read_json(path)
            for cue in payload['cues']:
                # JSON original start values can be integral; compare numerically.
                match = self._PARSED_CORRECTIONS.get((seg, float(cue['start'])))
                if match is not None:
                    cue.setdefault('machine_translation_original',cue['translation'])
                    cue['translation'] = match
                    cue['translation_review'] = 'context-reviewed-by-current-session'
            write_json(path,payload)
            for mode in ['zh','bilingual']:
                self.PIPE.TRANSLATE.write_srt(source/'subtitles'/f'{prefix}-{mode}.srt',payload['cues'],mode)
            self.PIPE.TRANSLATE.write_markdown(source/'subtitles'/f'{prefix}-bilingual.md',payload['cues'],segment['title'],segment['url'])
            result[seg] = payload['cues']
        return result

    @staticmethod
    def source_citations(text, videos):
        def replace(match):
            seg, hh, mm, ss = match.groups()
            seconds = int(hh)*3600+int(mm)*60+int(ss)
            require(seg in videos, f'Citation {match.group(0)} names unknown segment {seg}; known: {", ".join(videos)}')
            require(seconds <= videos[seg]['duration_seconds'],
                    f'Citation {match.group(0)} is past the end of {seg} ({videos[seg]["duration_seconds"]}s)')
            return f'[{seg} {hh}:{mm}:{ss}]({timestamp_url(videos[seg]["url"], seconds)})'
        return CITATION_RE.sub(replace, text)

    def index_entry(self, lecture):
        return self.style['index_entry'].format(lecture=lecture)

    def lecture_num(self, lecture):
        return next(n for n in self.batch['lectures'] if self.lecture_id(n)==lecture)

    def figure_block(self, frame, descriptor, cues, lecture):
        s = self.style['figure']
        title, visible, why = descriptor
        idx = self.OBS.choose_cue(cues, frame['seconds'])
        selected = [(s['before'],max(0,idx-1)), (s['current'],idx), (s['after'],min(len(cues)-1,idx+1))]
        target = f'assets/frames/{frame["segment"]}/{Path(frame["path"]).name}'
        lines = [s['heading'].format(title=title), '', f'![{title}]({target})', '',
                 s['source'].format(link=f'[{frame["segment"]} {stamp(frame["seconds"])}]({timestamp_url(frame["url"], frame["seconds"])})'), '',
                 s['visible'].format(text=visible), '', s['why'].format(text=why), '',
                 s['details_open'], '', s['details_note'], '']
        for label, i in selected:
            cue = cues[i]
            require(cue.get('translation_review'),
                    f'{lecture} figure cue {frame["segment"]}|{float(cue["start"])} has no reviewed translation; '
                    'add it to the caption-corrections file (inspect_context.py <course> cues <lecture>)')
            lines += [f'**{label} {stamp(cue["start"])}–{stamp(cue["end"])}**', '',
                      s['original_line'].format(text=cue['text']), '>', s['translation_line'].format(text=cue['translation']), '']
        lines += ['</details>', '']
        return '\n'.join(lines)

    @staticmethod
    def chapter_coverage(lecture, chapters, videos):
        """Turn spec chapters (segment, start, role, kind) into contiguous intervals covering every segment."""
        coverage = []
        for i,(seg,start,role,kind) in enumerate(chapters):
            require(seg in videos, f'{lecture}: chapter {i} names unknown segment {seg}')
            duration = videos[seg]['duration_seconds']
            end = chapters[i+1][1] if i+1<len(chapters) and chapters[i+1][0]==seg else duration
            require(0 <= start < end <= duration,
                    f'{lecture}: chapter {i} ({seg} {start}s-{end}s) is empty, reversed or past {duration}s')
            coverage.append(dict(segment=seg,seconds=start,start_seconds=start,end_seconds=end,
                                 role=f'{stamp(start)}–{stamp(end)} {role}（{kind}）', category=kind))
        for seg, video in videos.items():
            rows = [c for c in coverage if c['segment']==seg]
            require(rows, f'{lecture}: no chapter covers segment {seg}')
            require(rows[0]['seconds']==0, f'{lecture}: first chapter of {seg} starts at {rows[0]["seconds"]}s, not 0')
            require(rows[-1]['end_seconds']==video['duration_seconds'],
                    f'{lecture}: chapters of {seg} stop before its end ({video["duration_seconds"]}s)')
            gaps = [(a['end_seconds'],b['seconds']) for a,b in zip(rows,rows[1:]) if a['end_seconds']!=b['seconds']]
            require(not gaps, f'{lecture}: chapters of {seg} are not contiguous (end/start pairs {gaps}); '
                    'list each segment\'s chapters together and in time order')
        return coverage

    def published(self, lecture):
        path = self.study_dir(lecture)/'pipeline-manifest.json'
        return path.exists() and read_json(path)['stages'].get('publication',{}).get('status')=='complete'

    def compile_one(self, num):
        PIPE, OBS, VAULT, style = self.PIPE, self.OBS, self.VAULT, self.style
        spec = self.SPECS[num]
        lecture = self.lecture_id(num)
        source = self.study_dir(lecture)
        analysis = source/'analysis'
        manifest = read_json(source/'manifest.json')
        videos = {v['segment']:v for v in manifest['videos']}
        frames = manifest['visual_evidence']['frames']
        segments = read_json(source/'segments.json')['segments']
        cues = self.refine_selected_cues(source,lecture,segments)
        article = (analysis/'article-source.md').read_text(encoding='utf-8')
        descriptions = {}
        for index, descriptor in spec['figures'].items():
            frame = frames[index]
            descriptions.setdefault(frame['segment'], {})[Path(frame['path']).name] = dict(
                visible=descriptor[1], why=descriptor[2], learning_value='core',
                inference=style['figure']['inference_note'],
                concept_ids=[c['id'] for c in spec['concepts'] if c['evidence'][0]['segment']==frame['segment']][:5])
            token = '{{figure:'+str(index)+'}}'
            require(token in article, f'{lecture}: article-source.md has no {token} placeholder for spec figure {index}')
            article = article.replace(token,self.figure_block(frame,descriptor,cues[frame['segment']],lecture))
        # Copy sampled evidence assets, not new generated images.
        for f in frames:
            dest = source/'assets'/'frames'/f['segment']/Path(f['path']).name
            dest.parent.mkdir(parents=True,exist_ok=True)
            OBS.copy_if_changed(Path(f['path']),dest)
        concept_links = ' · '.join(OBS.concept_link(c) for c in spec['concepts'])
        navigation = style['navigation'].format(lecture=lecture, concepts=concept_links)
        article = self.source_citations(article.replace('{{navigation}}',navigation),videos)
        if '{{' in article:
            leftover = sorted(set(re.findall(r'\{\{[^}\n]{0,40}\}*', article)))
            raise PublicationError(f'{lecture}: unreplaced placeholders in article: {", ".join(leftover)}')
        coverage = self.chapter_coverage(lecture, spec['chapters'], videos)
        result = dict(article_markdown=article, thirty_second_review=spec['review'],learning_objectives=spec['objectives'],
                      course_map=spec['map'],timeline=coverage,concepts=spec['concepts'],
                      arguments=[self.source_citations(x,videos) for x in spec['arguments']],misconceptions=spec['misconceptions'],
                      omitted_ledger=[dict(segment=s,seconds=t,reason=r) for s,t,r in spec['omissions']],
                      memory_anchors=spec['anchors'],recall_questions=[dict(question=q,answer=a) for q,a in spec['questions']],
                      transfer_questions=spec['transfer'])
        result = PIPE.normalize_synthesis(result,manifest)
        require(len(result['concepts'])==len(spec['concepts']),
                f'{lecture}: {len(spec["concepts"])-len(result["concepts"])} concept(s) lost during normalization '
                '(check that every concept has evidence inside a known segment)')
        PIPE.validate_synthesis(result,list(videos),len((source/'analysis-input.md').read_text(encoding='utf-8')))
        fingerprint = hashlib.sha256((analysis/'article-source.md').read_bytes()).hexdigest()
        cache = dict(producer=self.profile['producer'],method=self.profile['analysis_method'],
                     article_source_sha256=fingerprint,result=result)
        write_json(analysis/'synthesis-session-v1.json',cache)
        write_json(analysis/'coverage-ledger.json',dict(complete_timeline=True,intervals=coverage))
        write_json(analysis/'visual-descriptions.json',descriptions)
        args = argparse.Namespace(course=self.course,lecture=lecture,overwrite_analysis=True)
        PIPE.publish_analysis(args,source,result)

        # Snapshot only files that this publication could augment, not a broad Vault backup.
        backup = analysis/'vault-before'
        paths = [VAULT/'concepts'/f'{OBS.safe_filename(c["term"])}.md' for c in result['concepts']]
        paths += [VAULT/'indexes'/'Lecture Index.md',VAULT/'indexes'/'Concept Index.md',VAULT/'00-Course-Map.md',VAULT/'.obsidian'/'graph.json']
        for p in paths:
            if p.exists():
                dest = backup/p.relative_to(VAULT)
                if not dest.exists():
                    dest.parent.mkdir(parents=True,exist_ok=True)
                    shutil.copy2(p,dest)
        lecture_dir = VAULT/'lectures'/lecture
        lecture_dir.mkdir(parents=True,exist_ok=True)
        sub = style['subtitle_page']
        subtitle_page = sub['header'].format(lecture=lecture)
        for seg in segments:
            prefix=subtitle_prefix(lecture, seg['id'])
            subtitle_page += sub['segment'].format(segment=seg['id'], url=seg['url'], duration=stamp(seg['duration_seconds']), prefix=prefix, lecture=lecture)
        (lecture_dir/f'{lecture}-subtitles.md').write_text(subtitle_page,encoding='utf-8')
        code = OBS.build_package(
            source,
            VAULT,
            self.course,
            lecture,
            analysis/'visual-descriptions.json',
            True,
            tag_prefix=self.profile['tag_prefix'],
            style=style,
            lecture_title=spec['title'],
            course_map_concept_separator=self.batch['course_map_concept_separator'],
            sort_lectures=self.batch['lectures'] if self.batch.get('sort_index_blocks') else None,
        )
        if code:
            raise RuntimeError(f'Vault link validation failed for {lecture}')
        # Portable source notes use the same evidence; add local visual-context artifact too.
        visual = (lecture_dir/f'{lecture}-visual-context.md').read_text(encoding='utf-8')
        visual = re.sub(r'!\[\[lectures/'+lecture+r'/(assets/[^\]]+)\]\]',style['portable_frame_link'],visual)
        (source/'visual-context.md').write_text(visual,encoding='utf-8')
        write_json(source/'publication-report.json',dict(
            course=self.course,lecture=lecture,title=spec['title'],segments=len(segments),
            duration_seconds=sum(v['duration_seconds'] for v in videos.values()),
            article_source_characters=len((analysis/'article-source.md').read_text(encoding='utf-8')),
            article_source_han_characters=len(re.findall(r'[\u4e00-\u9fff]',(analysis/'article-source.md').read_text(encoding='utf-8'))),
            article_characters=len(article),article_images=len(spec['figures']),sampled_frames=len(frames),
            inspected_frames=list(spec['figures']),concept_count=len(result['concepts']),
            coverage_intervals=len(coverage),subtitle_translation=self.profile['translation']['report_label'],
            reviewed_subtitle_cues=sum(bool(c.get('translation_review')) for group in cues.values() for c in group),
            article_path=str(lecture_dir/f'{lecture}-lecture-article.md'),validation='passed'))
        pipeline=read_json(source/'pipeline-manifest.json')
        now=dt.datetime.now(dt.timezone.utc).isoformat()
        pipeline['stages']['analysis']=dict(status='complete',updated_at=now,producer=self.profile['producer'],cache='analysis/synthesis-session-v1.json')
        pipeline['stages']['publication']=dict(status='complete',updated_at=now,vault=str(lecture_dir),validation='links and timeline passed')
        pipeline['updated_at']=now
        write_json(source/'pipeline-manifest.json',pipeline)
        print(json.dumps(read_json(source/'publication-report.json'),ensure_ascii=False))


def publisher(course, batch, vault=None, workspace=None):
    return Publisher(load_profile(course, vault, workspace), batch)


def batch_for(profile, num):
    for name, b in profile['batches'].items():
        if num in b['lectures']:
            return name
    raise SystemExit(f'Lecture {num} is in no batch of course-profiles/{profile["id"]}/profile.json')
