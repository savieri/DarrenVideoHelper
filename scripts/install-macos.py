#!/usr/bin/env python3
"""Transactional per-user installer; never migrate or delete jobs or media."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

PACKAGE = Path(__file__).resolve().parents[1]
HOST_NAME = 'com.darren.videohelper'
EXT_ID = 'mabnjnddplpelefjgohbjcoajnimpgna'
ROOT = Path(os.environ.get('DARREN_INSTALL_ROOT') or Path.home() / 'Library/Application Support/DarrenVideoHelper').absolute()
CHROME = Path(os.environ.get('DARREN_CHROME_MANIFEST_DIR') or Path.home() / 'Library/Application Support/Google/Chrome/NativeMessagingHosts')
ISOLATED = bool(os.environ.get('DARREN_INSTALL_ROOT'))


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp-' + str(os.getpid()))
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2))
    tmp.chmod(0o600)
    os.replace(tmp, path)


def atomic_link(path, target):
    tmp = path.with_name(path.name + '.tmp-' + str(os.getpid()))
    tmp.symlink_to(target)
    os.replace(tmp, path)


def registrations():
    paths = [CHROME / (HOST_NAME + '.json')]
    if not ISOLATED:
        for browser in ('Google/Chrome Beta', 'Google/Chrome Dev', 'Google/Chrome Canary', 'Chromium', 'Microsoft Edge', 'BraveSoftware/Brave-Browser'):
            p = Path.home() / 'Library/Application Support' / browser / 'NativeMessagingHosts' / (HOST_NAME + '.json')
            if p.exists():
                paths.append(p)
    return paths


def inventory():
    found = []
    paths = registrations()
    if not ISOLATED:
        for browser in ('Google/Chrome', 'Chromium', 'Microsoft Edge', 'BraveSoftware/Brave-Browser'):
            paths.append(Path('/Library') / browser / 'NativeMessagingHosts' / (HOST_NAME + '.json'))
    for p in paths:
        if p.exists():
            try:
                d = json.loads(p.read_text())
                target = Path(d.get('path') or '')
                found.append({'manifest': str(p), 'path': str(target), 'exists': target.is_file(), 'system': str(p).startswith('/Library/')})
            except (OSError, ValueError) as e:
                found.append({'manifest': str(p), 'error': str(e)})
    return found


def verify_package():
    info = json.loads((PACKAGE / 'build-info.json').read_text())
    ext = json.loads((PACKAGE / 'extension/build-info.json').read_text())
    runtime = json.loads((PACKAGE / 'runtime-manifest.json').read_text())
    if any(d.get('buildId') != info.get('buildId') for d in (ext, runtime)):
        raise RuntimeError('安装包构建标识不一致；请重新解压完整安装包。')
    if json.loads((PACKAGE / 'extension/manifest.json').read_text())['version'] != info['version']:
        raise RuntimeError('插件版本与安装包不一致。')
    checks = PACKAGE / 'checksums.json'
    if not checks.exists():
        raise RuntimeError('缺少安装包完整性清单 checksums.json。')
    for rel, digest in json.loads(checks.read_text()).items():
        path = PACKAGE / rel
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(PACKAGE.resolve()):
            raise RuntimeError(f'安装包文件不安全或缺失：{rel}')
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise RuntimeError(f'安装包文件校验失败：{rel}')
    return info


def selftest(native, info):
    env = {**os.environ, 'VIDEO_HELPER_LOG_PATH': str(ROOT / 'install-logs/self-test.log'), 'VIDEO_HELPER_STATE_DIR': str(ROOT / 'jobs')}
    out = subprocess.run([str(native / 'host-source'), '--self-test'], capture_output=True, text=True, env=env, timeout=90)
    if out.returncode:
        raise RuntimeError('Native Host 自检失败：' + out.stderr[-2000:])
    data = json.loads(out.stdout)
    if data.get('ok') is not True or data.get('version') != info['version'] or data.get('buildId') != info['buildId']:
        raise RuntimeError('Native Host 构建标识自检失败：' + out.stdout[-1000:])
    for tool in ('ffmpeg', 'ffprobe', 'yt-dlp'):
        if Path(data.get(tool) or '').resolve() != (native / 'bin' / tool).resolve():
            raise RuntimeError(f'Native Host 错误使用包外依赖：{tool}')
    return data


def unregister():
    removed = []
    for p in registrations():
        try:
            path = Path(json.loads(p.read_text()).get('path') or '').absolute()
            if path.is_relative_to(ROOT):
                p.unlink()
                removed.append(str(p))
        except (OSError, ValueError):
            continue
    print(json.dumps({'unregistered': removed, 'preserved': '下载文件、任务、缓存、旧版本、日志均已保留'}, ensure_ascii=False, indent=2))


def rollback():
    record = json.loads((ROOT / 'last-upgrade.json').read_text())
    previous = record.get('previousCurrent')
    if not previous:
        raise RuntimeError('上次安装没有可回滚的 current 版本；旧 native 目录与备份仍保留。')
    atomic_link(ROOT / 'current', previous)
    atomic_link(ROOT / 'extension', 'current/extension')
    for p, data in record['previousManifests'].items():
        if data is None:
            Path(p).unlink(missing_ok=True)
        else:
            atomic_json(Path(p), data)
    print('已恢复上次注册路径和组件；下载及任务缓存未改动。请完全退出并重启浏览器。')


def install(no_open):
    info = verify_package()
    build_id = info['buildId']
    if not build_id or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-' for c in build_id):
        raise RuntimeError('非法构建标识。')
    ROOT.mkdir(parents=True, exist_ok=True)
    releases = ROOT / 'releases'
    releases.mkdir(exist_ok=True)
    audit = inventory()
    print('旧 Native Host 注册检查：' + json.dumps(audit, ensure_ascii=False))
    release = releases / build_id
    stage = Path(tempfile.mkdtemp(prefix='.' + build_id + '-', dir=releases))
    try:
        for directory in ('native', 'extension'):
            shutil.copytree(PACKAGE / directory, stage / directory, symlinks=False, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        for name in ('build-info.json', 'runtime-manifest.json'):
            shutil.copy2(PACKAGE / name, stage / name)
        data = selftest(stage / 'native', info)
        if release.exists():
            old = json.loads((release / 'build-info.json').read_text())
            if old != info:
                raise RuntimeError('同构建号已存在不同文件；未覆盖旧版本。')
            for rel, digest in json.loads((PACKAGE / 'checksums.json').read_text()).items():
                if rel.startswith(('native/', 'extension/')) and not rel.endswith('.pyc'):
                    f = release / rel
                    if not f.is_file() or hashlib.sha256(f.read_bytes()).hexdigest() != digest:
                        raise RuntimeError('同构建号的已安装文件与安装包不同：' + rel)
            shutil.rmtree(stage)
            selftest(release / 'native', info)
        else:
            stage.rename(release)
        current = ROOT / 'current'
        previous = os.readlink(current) if current.is_symlink() else None
        if current.exists() and not current.is_symlink():
            raise RuntimeError('current 已被其他目录占用；未改动现有安装。')
        prior = {}
        for p in registrations():
            prior[str(p)] = json.loads(p.read_text()) if p.exists() else None
        stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        record = {'buildId': build_id, 'previousCurrent': previous, 'previousManifests': prior, 'registrationAudit': audit}
        backup = ROOT / 'backups' / stamp
        backup.mkdir(parents=True)
        atomic_json(backup / 'upgrade.json', record)
        extension = ROOT / 'extension'
        if extension.exists() and not extension.is_symlink():
            extension.rename(backup / 'extension')
        try:
            atomic_link(current, 'releases/' + build_id)
            atomic_link(extension, 'current/extension')
            manifest = {'name': HOST_NAME, 'description': 'Darren Video Helper ' + info['version'] + ' ' + build_id,
                        'path': str(current / 'native/host-source'), 'type': 'stdio', 'allowed_origins': ['chrome-extension://' + EXT_ID + '/']}
            for p in registrations():
                atomic_json(p, manifest)
            selftest(current / 'native', info)
        except BaseException:
            if previous:
                atomic_link(current, previous)
            else:
                current.unlink(missing_ok=True)
            for p, d in prior.items():
                if d is None:
                    Path(p).unlink(missing_ok=True)
                else:
                    atomic_json(Path(p), d)
            extension.unlink(missing_ok=True)
            if (backup / 'extension').exists():
                (backup / 'extension').rename(extension)
            elif previous:
                atomic_link(extension, 'current/extension')
            raise
        atomic_json(ROOT / 'last-upgrade.json', record)
        atomic_json(backup / 'self-test.json', data)
        print('安装完成：' + info['version'] + ' / ' + build_id)
        print('请完全退出并重启 Chrome，然后加载或重新加载固定插件目录：\n' + str(extension))
        print('旧任务、缓存、下载文件及旧 native 均已保留。此次安装未自动校验或清理旧任务。')
        if not no_open:
            subprocess.run(['/usr/bin/open', '-a', 'Google Chrome', 'chrome://extensions/'], capture_output=True)
            subprocess.run(['/usr/bin/open', str(extension)], capture_output=True)
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--no-open', action='store_true')
    p.add_argument('--non-interactive', action='store_true')
    p.add_argument('--unregister', action='store_true')
    p.add_argument('--rollback', action='store_true')
    args = p.parse_args()
    if args.unregister:
        unregister()
    elif args.rollback:
        rollback()
    else:
        install(args.no_open)


if __name__ == '__main__':
    main()
