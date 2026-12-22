"""日志配置。

2026-12-04 修：之前每次启动都会把 chaoxing.log 覆盖成空文件，9 MB 的历史说没就没。
现在启动时先把旧的 chaoxing.log（非空的话）改名归档成 chaoxing_<文件名里的日期>.log，
界面和脚本看到的 chaoxing.log 永远只有「本次运行」的内容，历史留档不丢。
"""
import datetime
import os

from loguru import logger
from tqdm import tqdm
import sys

tqdm_stream = sys.stderr


def tqdm_sink(msg):
    tqdm.write(msg.rstrip(), file=tqdm_stream)
    tqdm_stream.flush()


LOG_PATH = "chaoxing.log"
ARCHIVE_PREFIX = "chaoxing_"
ARCHIVE_KEEP_DAYS = 30


def _archive_name(folder: str, day: datetime.date, path: str) -> str:
    """挑一个不覆盖已有归档的名字。"""
    base = os.path.join(folder, "%s%s" % (ARCHIVE_PREFIX, day.strftime("%Y%m%d")))
    if not os.path.exists(base + ".log"):
        return base + ".log"
    n = 1
    while os.path.exists("%s_%d.log" % (base, n)):
        n += 1
    return "%s_%d.log" % (base, n)


def rotate_on_start(path: str = LOG_PATH) -> str:
    """把上一次留下的日志归档，返回归档后的路径（没有可归档的就返回空串）。

    - 文件不存在 / 是空文件：什么都不做
    - 成功改名：返回新路径
    - 改名失败（被占用等）：原样保留，返回空串，绝不删数据
    """
    try:
        if not os.path.exists(path) or os.path.getsize(path) == 0:
            return ""
    except OSError:
        return ""
    folder = os.path.dirname(os.path.abspath(path))
    mtime = datetime.date.fromtimestamp(os.path.getmtime(path))
    # 文件里第一行带完整时间戳，优先用它的日期（比 mtime 更准）
    day = mtime
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fp:
            head = fp.readline()
        if len(head) >= 10 and head[:4].isdigit() and head[4] == "-":
            day = datetime.date(int(head[:4]), int(head[5:7]), int(head[8:10]))
    except OSError:
        pass
    dst = _archive_name(folder, day, path)
    try:
        os.rename(path, dst)
    except OSError:
        return ""
    return dst


def prune_archives(folder: str = ".", keep_days: int = ARCHIVE_KEEP_DAYS) -> list:
    """删掉超过 keep_days 的归档，返回删掉的文件名列表。"""
    gone = []
    limit = datetime.date.today() - datetime.timedelta(days=keep_days)
    try:
        names = os.listdir(folder)
    except OSError:
        return gone
    for name in names:
        if not name.startswith(ARCHIVE_PREFIX) or not name.endswith(".log"):
            continue
        stem = name[len(ARCHIVE_PREFIX):-4].split("_")[0]
        if len(stem) != 8 or not stem.isdigit():
            continue
        try:
            day = datetime.date(int(stem[:4]), int(stem[4:6]), int(stem[6:8]))
        except ValueError:
            continue
        if day < limit:
            try:
                os.remove(os.path.join(folder, name))
                gone.append(name)
            except OSError:
                pass
    return gone


_ARCHIVED = rotate_on_start()
try:
    prune_archives(".")
except Exception:  # noqa: BLE001  归档清理不许影响主流程
    pass

logger.remove()
logger.add(tqdm_sink, colorize=True, enqueue=True)
# 单文件超 10 MB 时 loguru 自己会把它改成 chaoxing.<时间>.log，历史仍然保留
logger.add(LOG_PATH, rotation="10 MB", retention=30, level="TRACE", encoding="utf-8")
