"""Conservative macOS download cache collection. Call while holding job_lock."""
import hashlib
import json
import re
import time
from pathlib import Path
from reliability import fingerprint

TTL = 72 * 3600
LIMIT = 20 * 1024**3
RESERVE = 5 * 1024**3


def usage(h, directory):
    # The new-job threshold excludes protected pre-upgrade failures.
    total = 0
    for ledger in h.STATE_DIR.glob('*.json'):
        try:
            if ledger.is_symlink():
                continue
            state = json.loads(ledger.read_text())
            final = Path(state.get('outputPath') or '')
            if not state.get('expireCache') or state.get('cacheCleanedAt') or final.parent != directory:
                continue
            for suffix in ('', '.video', '.audio'):
                root = h.job_temp_dir(directory, final.stem + suffix)
                if root.resolve() == root and root.exists():
                    total += sum(p.stat().st_size for p in root.iterdir() if not p.is_symlink() and p.is_file())
            candidate = Path((state.get('postprocess') or {}).get('candidatePath') or '')
            if candidate.parent == directory and candidate.name.startswith('.darren-'):
                for p in (candidate, candidate.with_suffix('.normalized.ts')):
                    if not p.is_symlink() and p.is_file():
                        total += p.stat().st_size
        except (ValueError, OSError, TypeError, AttributeError):
            continue
    return total


def collect(h, job, apply=False):
    state = h.read_state(job)
    final = Path(state.get('outputPath') or '')
    token = hashlib.sha256(job.encode()).hexdigest()[:24]
    post = state.get('postprocess') or {}
    if (state.get('jobId') != job or not final.name.endswith(' ' + token + '.mp4')
            or final.resolve() != final or final.is_symlink() or state.get('cacheCleanedAt')
            or state.get('engine') == 'checkpoint-hls' or state.get('validationPending')):
        return 0
    success = state.get('status') == 'completed'
    cutoff = time.time() - TTL
    if success:
        if not (post.get('published') and post.get('validated') and final.is_file()):
            return 0
    elif (state.get('status') not in ('failed', 'incomplete') or not state.get('expireCache')
          or state.get('updatedAt', time.time()) > cutoff or final.exists() or post.get('published')):
        return 0
    files = set()
    dirs = []
    for suffix in ('', '.video', '.audio'):
        stem = final.stem + suffix
        root = h.job_temp_dir(final.parent, stem)
        if root.resolve() != root or root.is_symlink():
            return 0
        dirs.append(root)
        if not root.exists():
            continue
        for p in root.iterdir():
            if p.is_symlink() or not p.is_file():
                return 0
            if p.name in ('download-complete.json', 'download-complete.tmp') or re.fullmatch(
                    re.escape(stem) + r'(?:\.f[\w-]+)?\.(?:mp4|webm|m4a|ts|mkv|mov|aac|opus)(?:\.part|\.ytdl|\.part-Frag\d+(?:\.part)?)?', p.name):
                files.add(p)
            else:
                return 0
    identity = post.get('inputHash', '')
    if re.fullmatch('[0-9a-f]{64}', identity):
        key = hashlib.sha256((job + identity).encode()).hexdigest()[:24]
        pending = final.parent / ('.darren-' + key + '.pending.mp4')
        if str(pending) == post.get('candidatePath'):
            for p in (pending, pending.with_suffix('.normalized.ts')):
                if p.is_symlink():
                    return 0
                if p.is_file():
                    files.add(p)
    if not files or (not success and any(p.stat().st_mtime > cutoff for p in files)):
        return 0
    snapshot = {p: p.stat() for p in files}
    if success:
        inputs = {Path(e['path']) for e in state.get('downloadInputs', [])}
        if not inputs or not inputs <= files or fingerprint(final)['sha256'] != post.get('publishedSha256'):
            return 0
    if any(p.is_symlink() or p.resolve() != p or p.stat() != st for p, st in snapshot.items()):
        return 0
    size = sum(st.st_size for st in snapshot.values())
    if apply:
        for p in sorted(files, key=lambda x: x.name != 'download-complete.json'):
            p.unlink()
        for folder in dirs:
            try:
                folder.rmdir()
            except OSError:
                pass
        h.write_state(job, dict(cacheCleanedAt=time.time(), cacheBytesRemoved=size,
                                downloadComplete=False, downloadInputs=[], canResume=False, cacheExpired=not success))
    return size


def sweep(h, apply=False, managed_only=False):
    result = dict(jobs=0, bytes=0, skippedErrors=0, apply=apply)
    with h.job_lock('cache-maintenance-v1'):
        for ledger in h.STATE_DIR.glob('*.json'):
            try:
                if ledger.is_symlink():
                    continue
                state = json.loads(ledger.read_text())
                if managed_only and not state.get('expireCache'):
                    continue
                job = state.get('jobId')
                if not job or ledger != h.state_path(job) or state.get('cacheCleanedAt'):
                    continue
                with h.job_lock(job):
                    size = collect(h, job, apply)
                result['jobs'] += int(size > 0)
                result['bytes'] += size
            except h.JobBusy:
                continue
            except Exception:
                result['skippedErrors'] += 1
    return result
