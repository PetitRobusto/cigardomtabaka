"""Check persisted page boundaries before resuming or importing a Nyon run."""
import hashlib
import json

PER_PAGE = 24


def page_digest(started_at, total, number, rows):
    data = json.dumps([started_at, total, number, rows], sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(data.encode()).hexdigest()


def check_pages(payload):
    rows, total, started = payload['rows'], payload['total'], payload['started_at']
    if type(total) is not int or not 1 <= total <= 2400 or not isinstance(rows, list):
        raise ValueError('尼翁目录数量异常')
    if len(rows) > total or (len(rows) < total and len(rows) % PER_PAGE):
        raise ValueError('目录断点无效')
    expected = [page_digest(started, total, pos // PER_PAGE + 1, rows[pos:pos + PER_PAGE])
                for pos in range(0, len(rows), PER_PAGE)]
    if payload.get('pages') != expected:
        raise ValueError('缺页或目录内容与已采集页面不符')
