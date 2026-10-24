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


def stamp(seconds):
    n = int(round(seconds))
    return f'{n//3600:02d}:{n//60%60:02d}:{n%60:02d}'


def managed(existing, name, block):
    start, end = f'<!-- {name}:start -->', f'<!-- {name}:end -->'
    new = f'{start}\n{block.rstrip()}\n{end}'
    if start in existing and end in existing:
        return existing.split(start,1)[0]+new+existing.split(end,1)[1]
    return existing.rstrip()+'\n\n'+new+'\n'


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
        self.OBS.TAG_PREFIX = profile['tag_prefix']
        self.SPECS = load(f'session_specs_{tag}', profile['folder']/self.batch['specs']).SPECS
        self.CORRECTIONS = read_json(profile['folder']/self.batch['corrections'])
        self.original_concept = self.OBS.render_concept_note
        self.OBS.render_concept_note = self.preserve_concept
        self.OBS.write_indexes = self.preserve_indexes

    def lecture_id(self, num):
        return self.profile['lecture_id'].format(num=num)

    def study_dir(self, lecture):
        return self.ROOT/self.profile['study_dir'].format(course=self.course, lecture=lecture)

    def refine_selected_cues(self, source, lecture, segments):
        result = {}
        for segment in segments:
            seg = segment['id']
            prefix = f'{lecture}-{seg.split(".")[1]}'
            path = source/'subtitles'/f'{prefix}-bilingual.json'
            payload = read_json(path)
            for cue in payload['cues']:
                # JSON original start values can be integral; compare numerically.
                match = next((v for k,v in self.CORRECTIONS.items() if k.split('|')[0]==seg and float(k.split('|')[1])==float(cue['start'])), None)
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
            assert seg in videos and seconds <= videos[seg]['duration_seconds'], match.group(0)
            return f'[{seg} {hh}:{mm}:{ss}]({videos[seg]["url"]}&t={seconds}s)'
        return re.sub(r'\[(\d{2}\.\d+) (\d{2}):(\d{2}):(\d{2})\](?!\()', replace, text)

    def preserve_concept(self, concept, by_id, used_by, lecture, source_url, existing='', lecture_artifact='notes'):
        OBS, s = self.OBS, self.style['concept_increment']
        generated = self.original_concept(concept, by_id, used_by, lecture, source_url, '', lecture_artifact)
        if not existing:
            return generated
        occurrences = OBS.extract_occurrences(existing)
        new_occ = OBS.extract_occurrences(generated)
        occurrences = [line for line in occurrences if not line.startswith(f'- [[lectures/{lecture}/')]+new_occ
        if OBS.OCCURRENCES_START in existing and OBS.OCCURRENCES_END in existing:
            before, rest = existing.split(OBS.OCCURRENCES_START,1)
            _, after = rest.split(OBS.OCCURRENCES_END,1)
            existing = before+OBS.OCCURRENCES_START+'\n'+'\n'.join(occurrences)+'\n'+OBS.OCCURRENCES_END+after
        else:
            existing += s['occurrences_heading']+OBS.OCCURRENCES_START+'\n'+'\n'.join(occurrences)+'\n'+OBS.OCCURRENCES_END+'\n'
        prereq = [OBS.concept_link(by_id[i]) for i in concept['prerequisite_ids']]
        block = s['block'].format(
            lecture=lecture, brief_definition=concept['brief_definition'], mechanism=concept['mechanism'],
            analogy=concept['analogy'], misconception=concept['misconception'],
            prerequisites=' · '.join(prereq) if prereq else s['no_prerequisites'],
            evidence=' · '.join(OBS.concept_evidence_links(concept, source_url)))
        return managed(existing, f'study-{lecture}', block)

    def index_entry(self, lecture):
        return self.style['index_entry'].format(lecture=lecture)

    def preserve_indexes(self, vault, course, lecture, concepts, manifest):
        OBS, s = self.OBS, self.style['indexes']
        (vault/'indexes').mkdir(exist_ok=True)
        entry = self.index_entry(lecture)
        path = vault/'indexes'/'Lecture Index.md'
        existing = path.read_text(encoding='utf-8') if path.exists() else s['lecture_index_header'].format(course=course)
        path.write_text(managed(existing, f'study-{lecture}', entry), encoding='utf-8')
        path = vault/'indexes'/'Concept Index.md'
        existing = path.read_text(encoding='utf-8') if path.exists() else s['concept_index_header'].format(course=course)
        for c in concepts:
            target = OBS.concept_path(c['term'])
            if f'[[{target}|' not in existing and f'[[{target}]]' not in existing:
                existing += f'\n- {OBS.concept_link(c)}：{c["brief_definition"]}'
        path.write_text(existing.rstrip()+'\n', encoding='utf-8')
        path = vault/'00-Course-Map.md'
        existing = path.read_text(encoding='utf-8') if path.exists() else s['course_map_header'].format(course=course)
        title = self.SPECS[self.lecture_num(lecture)]['title']
        block = s['course_map_block'].format(lecture=lecture, title=title)+entry+'\n\n'
        block += self.batch['course_map_concept_separator'].join(OBS.concept_link(c) for c in concepts[:4])+'\n'
        path.write_text(managed(existing, f'study-{lecture}', block), encoding='utf-8')
        if self.batch.get('sort_index_blocks'):
            self.sort_index_blocks(vault)

    def lecture_num(self, lecture):
        return next(n for n in self.batch['lectures'] if self.lecture_id(n)==lecture)

    def sort_index_blocks(self, vault):
        """Keep this batch's managed blocks in lecture order even when published out of order."""
        ids = '|'.join(re.escape(n) for n in self.batch['lectures'])
        pattern = r'<!-- study-lec('+ids+r'):start -->.*?<!-- study-lec\1:end -->'
        for path in [vault/'00-Course-Map.md',vault/'indexes'/'Lecture Index.md']:
            body = path.read_text(encoding='utf-8')
            matches = list(re.finditer(pattern,body,re.S))
            blocks = iter(sorted((m.group(0) for m in matches),key=lambda s:int(re.search(r'lec(\d+)',s)[1])))
            body = re.sub(pattern,lambda m:next(blocks),body,flags=re.S)
            path.write_text(body,encoding='utf-8')

    def figure_block(self, frame, descriptor, cues, lecture):
        s = self.style['figure']
        title, visible, why = descriptor
        idx = self.OBS.choose_cue(cues, frame['seconds'])
        selected = [(s['before'],max(0,idx-1)), (s['current'],idx), (s['after'],min(len(cues)-1,idx+1))]
        target = f'assets/frames/{frame["segment"]}/{Path(frame["path"]).name}'
        lines = [s['heading'].format(title=title), '', f'![{title}]({target})', '',
                 s['source'].format(link=f'[{frame["segment"]} {stamp(frame["seconds"])}]({frame["url"]}&t={int(frame["seconds"])}s)'), '',
                 s['visible'].format(text=visible), '', s['why'].format(text=why), '',
                 s['details_open'], '', s['details_note'], '']
        for label, i in selected:
            cue = cues[i]
            assert cue.get('translation_review'), (frame['segment'],cue['start'])
            lines += [f'**{label} {stamp(cue["start"])}–{stamp(cue["end"])}**', '',
                      s['original_line'].format(text=cue['text']), '>', s['translation_line'].format(text=cue['translation']), '']
        lines += ['</details>', '']
        return '\n'.join(lines)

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
            assert token in article, (lecture,index)
            article = article.replace(token,self.figure_block(frame,descriptor,cues[frame['segment']],lecture))
        # Copy sampled evidence assets, not new generated images.
        for f in frames:
            dest = source/'assets'/'frames'/f['segment']/Path(f['path']).name
            dest.parent.mkdir(parents=True,exist_ok=True)
            OBS.copy_if_changed(Path(f['path']),dest)
        concept_links = ' · '.join(OBS.concept_link(c) for c in spec['concepts'])
        navigation = style['navigation'].format(lecture=lecture, concepts=concept_links)
        article = self.source_citations(article.replace('{{navigation}}',navigation),videos)
        assert '{{' not in article
        coverage = []
        for i,(seg,start,role,kind) in enumerate(spec['chapters']):
            end = spec['chapters'][i+1][1] if i+1<len(spec['chapters']) and spec['chapters'][i+1][0]==seg else videos[seg]['duration_seconds']
            assert 0 <= start < end <= videos[seg]['duration_seconds']
            coverage.append(dict(segment=seg,seconds=start,start_seconds=start,end_seconds=end,
                                 role=f'{stamp(start)}–{stamp(end)} {role}（{kind}）', category=kind))
        for seg in videos:
            rows = [c for c in coverage if c['segment']==seg]
            assert rows[0]['seconds']==0 and rows[-1]['end_seconds']==videos[seg]['duration_seconds']
            assert all(a['end_seconds']==b['seconds'] for a,b in zip(rows,rows[1:]))
        result = dict(article_markdown=article, thirty_second_review=spec['review'],learning_objectives=spec['objectives'],
                      course_map=spec['map'],timeline=coverage,concepts=spec['concepts'],
                      arguments=[self.source_citations(x,videos) for x in spec['arguments']],misconceptions=spec['misconceptions'],
                      omitted_ledger=[dict(segment=s,seconds=t,reason=r) for s,t,r in spec['omissions']],
                      memory_anchors=spec['anchors'],recall_questions=[dict(question=q,answer=a) for q,a in spec['questions']],
                      transfer_questions=spec['transfer'])
        result = PIPE.normalize_synthesis(result,manifest)
        assert len(result['concepts'])==len(spec['concepts']), 'Lost concept evidence'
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
            prefix=f'{lecture}-{seg["id"].split(".")[1]}'
            subtitle_page += sub['segment'].format(segment=seg['id'], url=seg['url'], duration=stamp(seg['duration_seconds']), prefix=prefix, lecture=lecture)
        (lecture_dir/f'{lecture}-subtitles.md').write_text(subtitle_page,encoding='utf-8')
        graph_path=VAULT/'.obsidian'/'graph.json'
        previous_graph=graph_path.read_bytes() if graph_path.exists() else None
        try:
            code=OBS.build_package(source,VAULT,self.course,lecture,analysis/'visual-descriptions.json',True)
        finally:
            if previous_graph is not None:
                graph_path.write_bytes(previous_graph)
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
            article_source_han_characters=len(re.findall(r'[一-鿿]',(analysis/'article-source.md').read_text(encoding='utf-8'))),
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
