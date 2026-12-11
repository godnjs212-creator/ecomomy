"""
로컬 ↔ 클라우드(GitHub) 시간 기준 양방향 동기화 도우미
=========================================================
1. pre        : 검증 실행 전 클라우드 최신 이력 가져오기
2. post       : 검증 실행 후 결과를 자동으로 GitHub에 커밋 & 푸시
3. smart-pull : 로컬 vs 클라우드 run_timestamp 비교 후 더 최신 결과 유지/동기화
"""

import datetime
import json
import os
import subprocess
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LATEST_JSON = os.path.join(BASE_DIR, "results", "latest.json")
RESULTS_FILES = [
    "results/latest.json",
    "results/latest_data.js",
    "results/history_index.json",
    "results/history_data.js",
]


def run_git(args: list, check: bool = False):
    return subprocess.run(
        ["git"] + args,
        cwd=BASE_DIR,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
    )


def has_origin() -> bool:
    r = run_git(["remote", "get-url", "origin"])
    return r.returncode == 0 and bool(r.stdout.strip())


def get_local_ts() -> str:
    try:
        with open(LATEST_JSON, "r", encoding="utf-8") as f:
            return json.load(f).get("run_timestamp", "") or ""
    except Exception:
        return ""


def get_remote_ts() -> str:
    r = run_git(["show", "origin/main:results/latest.json"])
    if r.returncode != 0 or not r.stdout.strip():
        return ""
    try:
        return json.loads(r.stdout).get("run_timestamp", "") or ""
    except Exception:
        return ""


def restore_shared_results():
    run_git(["checkout", "--"] + RESULTS_FILES)


def cmd_pre():
    if not has_origin():
        return
    print("  ☁️ 클라우드 최신 이력 확인 중...")
    f = run_git(["fetch", "origin", "main"])
    if f.returncode != 0:
        print("  ⚠️ 클라우드 연결 불가 (오프라인 모드로 계속 진행)")
        return
    restore_shared_results()
    p = run_git(["pull", "--ff-only", "origin", "main"])
    if p.returncode != 0:
        run_git(["pull", "--rebase", "--autostash", "origin", "main"])


def cmd_post():
    if not has_origin():
        print("  ℹ️ 원격 저장소(origin) 미연결 — 로컬 저장만 완료")
        return
    print("\n[3단계] 최신 검증 결과를 GitHub 클라우드에 자동 업로드 중...")
    run_git(["add", "results/", "data/youtube_videos.json"])
    diff = run_git(["diff", "--staged", "--quiet"])
    if diff.returncode == 0:
        print("  ✅ 변경 사항 없음 (이미 최신 상태)")
        return

    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    c = run_git(["commit", "-m", f"chore: 로컬 시장 검증 동기화 ({now_str})"])
    if c.returncode != 0:
        print("  ⚠️ 커밋 실패:", c.stderr.strip())
        return

    push = run_git(["push", "origin", "main"])
    if push.returncode != 0:
        # 원격이 앞서 있으면 rebase 후 재시도
        run_git(["pull", "--rebase", "origin", "main"])
        push = run_git(["push", "origin", "main"])

    if push.returncode == 0:
        print("  ✅ 클라우드(GitHub) 자동 업로드 완료!")
    else:
        print("  ⚠️ 클라우드 푸시 실패 (오프라인 또는 인증 필요):", push.stderr.strip())


def cmd_smart_pull(quiet: bool = False):
    if not has_origin():
        if not quiet:
            print("[안내] 아직 GitHub 원격 저장소(origin)가 연결되지 않았습니다.")
        return 1

    f = run_git(["fetch", "origin", "main"])
    if f.returncode != 0:
        if not quiet:
            print("[경고] GitHub 서버에 연결할 수 없습니다. 로컬 저장된 결과를 사용합니다.")
        return 1

    local_ts = get_local_ts()
    remote_ts = get_remote_ts()

    if not quiet:
        print(f"  📌 로컬 최신 시각:   {local_ts or '없음'}")
        print(f"  ☁️ 클라우드 최신 시각: {remote_ts or '없음'}")

    if remote_ts and local_ts and local_ts > remote_ts:
        if not quiet:
            print("\n  ✅ 내 PC의 결과가 클라우드보다 더 최신입니다! (덮어쓰지 않고 클라우드로 업로드합니다)")
        cmd_post()
        return 0

    if remote_ts and local_ts and remote_ts == local_ts:
        # 파일 차이만 있을 수 있으니 clean pull 시도
        restore_shared_results()
        run_git(["pull", "--ff-only", "origin", "main"])
        if not quiet:
            print("\n  ✅ 이미 클라우드와 동일한 최신 상태입니다.")
        return 0

    # 클라우드가 더 최신인 경우
    restore_shared_results()
    p = run_git(["pull", "--ff-only", "origin", "main"])
    if p.returncode != 0:
        p = run_git(["pull", "--rebase", "--autostash", "origin", "main"])

    if p.returncode == 0:
        if not quiet:
            print("\n  ✅ 클라우드의 더 최신 검증 결과를 성공적으로 가져왔습니다.")
        return 0
    else:
        if not quiet:
            print("\n  ⚠️ 동기화 중 충돌 발생:", p.stderr.strip())
        return 1


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else "smart-pull"
    quiet = "--quiet" in sys.argv
    if action == "pre":
        cmd_pre()
    elif action == "post":
        cmd_post()
    elif action == "smart-pull":
        sys.exit(cmd_smart_pull(quiet=quiet))
