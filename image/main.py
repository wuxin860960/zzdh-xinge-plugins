# -*- coding: utf-8 -*-
"""
XinGeAPI 图片插件（字字动画）
站点: https://xingeapi.traesite.cn
接口: POST /v1/images/generations (OpenAI 兼容, 同步返回)
鉴权: Authorization: Bearer sk-xinge-...

设计参照字字动画官方推荐插件 nano_banana_plugin_geeknow：
公告栏 + 注册链接 + 服务节点 + 更新检查 + 模型联动 + 超时/重试
+ SQLite 任务日志 + 实时日志 + 手动拉图 + 标准 SDK 契约。
模型价格与可用状态以站点 /api/catalog 实时目录为准（普通用户 default 分组实际售价）。
"""
import os
import sys
import re
import json
import time
import base64
import hashlib
import logging
import collections
import sqlite3
import shutil
import threading
import zipfile
from pathlib import Path
from datetime import datetime
from io import BytesIO

import requests

def _is_proxy_error(exc):
    """识别本机代理端口失效（如 Clash 退出后的 WinError 10061 / ProxyError）。"""
    msg = str(exc)
    return ('ProxyError' in type(exc).__name__
            or 'Cannot connect to proxy' in msg
            or '10061' in msg
            or '代理' in msg)


def _http_call(method, url, **kwargs):
    """默认走系统代理；若本地代理不可用则自动绕过环境变量直连重试一次。"""
    try:
        return requests.request(method, url, **kwargs)
    except Exception as exc:
        if not _is_proxy_error(exc):
            raise
        session = requests.Session()
        session.trust_env = False
        try:
            return session.request(method, url, **kwargs)
        except Exception as exc2:
            if _is_proxy_error(exc2):
                raise RuntimeError(
                    '本地代理不可用（WinError 10061）：请关闭系统代理或启动代理软件，'
                    '再重启字字动画；如必须使用代理请确认代理端口与软件设置一致'
                ) from exc2
            raise


def _http_get(url, **kwargs):
    return _http_call('GET', url, **kwargs)


def _http_post(url, **kwargs):
    return _http_call('POST', url, **kwargs)

_PLUGIN_FILE = __file__
_PLUGIN_VERSION = "2.1.10"
_PLUGIN_ID = "image"

# sys.path: 兼容 _internal 目录结构导入 plugin_utils
try:
    sys.path.insert(0, str(Path(__file__).parent.parent.parent))
    from plugin_utils import load_plugin_config, update_plugin_param
except Exception:
    def _cfg_path(plugin_file):
        p = Path(plugin_file)
        try:
            idx = p.parts.index('plugins')
            root = Path(p.parts[0]) / Path(*p.parts[1:idx])
            return root / 'user_resources' / 'plugins' / 'image_plugins' / p.parent.name / 'config.json'
        except Exception:
            return p.parent / 'config.json'

    def load_plugin_config(plugin_file):
        try:
            cp = _cfg_path(plugin_file)
            if cp.exists():
                with open(cp, 'r', encoding='utf-8') as f:
                    return json.load(f)
        except Exception:
            pass
        return {}

    def update_plugin_param(plugin_file, key, value):
        try:
            cp = _cfg_path(plugin_file)
            cp.parent.mkdir(parents=True, exist_ok=True)
            data = load_plugin_config(plugin_file)
            data[key] = value
            with open(cp, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"[XinGe图片] 保存参数失败: {e}")

# ==================== 常量 ====================
_DEFAULT_BASE_URL = "https://xingeapi.traesite.cn"

_BASE_URL_OPTIONS = [
    ("主节点", "https://xingeapi.traesite.cn"),
]
_VALID_BASE_URLS = {url.rstrip('/') for _, url in _BASE_URL_OPTIONS}

# 内置公告（无需外部 API，避免依赖中转站公告接口）
_BUILTIN_ANNOUNCEMENT = (
    "XinGeAPI 图片中转插件 · 价格以 xingeapi.traesite.cn 站内为准。"
    "本插件为第三方工具，软件未与任何中转平台达成合作，不对任何中转平台的安全性负责，请谨慎辨别。"
)

# 图片模型库: 显示名 -> {api, vendor, price, resolution}（价格显示沿用现状）
MODEL_DB = {
    's-gpt-image-2.5-sunburst': {'api': 's-gpt-image-2.5-sunburst', 'vendor': 'OpenAI', 'price': 0.0567, 'priceText': '1K ¥0.0567/次 · 2K / 4K ¥0.068/次', 'resolution': '1K ¥0.0567/次 · 2K / 4K ¥0.068/次'},
    's-gpt-image-2.6-sunburst': {'api': 's-gpt-image-2.6-sunburst', 'vendor': 'OpenAI', 'price': 0.0567, 'priceText': '1K ¥0.0567/次 · 2K / 4K ¥0.068/次', 'resolution': '1K ¥0.0567/次 · 2K / 4K ¥0.068/次'},
    's-gpt-image-2.5-flare': {'api': 's-gpt-image-2.5-flare', 'vendor': 'OpenAI', 'price': 0.0567, 'priceText': '1K ¥0.0567/次 · 2K / 4K ¥0.068/次', 'resolution': '1K ¥0.0567/次 · 2K / 4K ¥0.068/次'},
    'gpt-image-2.5-sunburst-特价': {'api': 'gpt-image-2.5-sunburst-特价', 'vendor': 'OpenAI', 'price': 0.044, 'priceText': '¥0.044/次', 'resolution': '1K/2K/4K 均 ¥0.044'},
    's-gpt-image-2': {'api': 's-gpt-image-2', 'vendor': 'OpenAI', 'price': 0.0567, 'priceText': '1K ¥0.0567/次 · 2K / 4K ¥0.068/次', 'resolution': '1K ¥0.0567/次 · 2K / 4K ¥0.068/次'},
    's-gpt-image-2.6-flare': {'api': 's-gpt-image-2.6-flare', 'vendor': 'OpenAI', 'price': 0.0567, 'priceText': '1K ¥0.0567/次 · 2K / 4K ¥0.068/次', 'resolution': '1K ¥0.0567/次 · 2K / 4K ¥0.068/次'},
    'gpt-image-2.5-flare-特价': {'api': 'gpt-image-2.5-flare-特价', 'vendor': 'OpenAI', 'price': 0.034, 'priceText': '¥0.034/次', 'resolution': '1K/2K/4K 均 ¥0.034'},
    'gpt-image-2.6-flare-特价': {'api': 'gpt-image-2.6-flare-特价', 'vendor': 'OpenAI', 'price': 0.034, 'priceText': '¥0.034/次', 'resolution': '1K/2K/4K 均 ¥0.034'},
    'gpt-image-2-特价': {'api': 'gpt-image-2-特价', 'vendor': 'OpenAI', 'price': 0.034, 'priceText': '¥0.034/次', 'resolution': '1K/2K/4K 均 ¥0.034'},
}

DEFAULT_MODEL = 'gpt-image-2.6-flare-特价'
_DELISTED_MODELS = set(['gpt-image-2.6-sunburst-特价'])
_BUILTIN_MODEL_DB = MODEL_DB.copy()
_MODELS_CACHE_FILE = Path(__file__).parent / 'models_cache.json'


def _load_models_cache():
    try:
        if not _MODELS_CACHE_FILE.exists():
            return None
        obj = json.loads(_MODELS_CACHE_FILE.read_text(encoding='utf-8'))
        rows = obj.get('models') if isinstance(obj, dict) else None
        if isinstance(rows, list) and rows and all(isinstance(r, dict) and r.get('name') for r in rows):
            return rows
    except Exception:
        pass
    return None


def _save_models_cache(models):
    try:
        _MODELS_CACHE_FILE.write_text(
            json.dumps({'version': _PLUGIN_VERSION,
                        'updated_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                        'models': models}, ensure_ascii=False, indent=2),
            encoding='utf-8')
    except Exception as e:
        print(f"[{_PLUGIN_ID}] 保存模型缓存失败: {e}")


def _restore_models_from_cache():
    rows = _load_models_cache()
    if not rows:
        return
    MODEL_DB.clear()
    for row in rows:
        name = str(row.get('name') or '').strip()
        if not name:
            continue
        if name in _DELISTED_MODELS:
            continue
        MODEL_DB[name] = {k: v for k, v in row.items() if k != 'name'}
    if not MODEL_DB:
        MODEL_DB.update(_BUILTIN_MODEL_DB)
    _sync_default_model()
    if DEFAULT_MODEL not in MODEL_DB:
        MODEL_DB.update({k: v for k, v in _BUILTIN_MODEL_DB.items()})
        _sync_default_model()


_DEFAULT_MODEL_CANDIDATES = ('gpt-image-2.6-flare-特价', 's-gpt-image-2.6-flare', 's-gpt-image-2')


def _pick_default_model():
    for cand in _DEFAULT_MODEL_CANDIDATES:
        if cand in MODEL_DB and cand not in _DELISTED_MODELS:
            return cand
    for cand in _DEFAULT_MODEL_CANDIDATES:
        if cand in _BUILTIN_MODEL_DB:
            return cand
    return next((k for k in MODEL_DB if k not in _DELISTED_MODELS), '')


def _sync_default_model():
    global DEFAULT_MODEL
    if DEFAULT_MODEL in _DELISTED_MODELS or DEFAULT_MODEL not in MODEL_DB:
        DEFAULT_MODEL = _pick_default_model()
    return DEFAULT_MODEL


def _fix_config_model():
    """配置里残留已下架模型时自动校正为当前可用模型并写盘。"""
    try:
        cfg_now = load_plugin_config(_PLUGIN_FILE)
        cur = str(cfg_now.get('model') or '').strip()
        if cur and (cur not in MODEL_DB or cur in _DELISTED_MODELS):
            new = _sync_default_model()
            if new:
                update_plugin_param(_PLUGIN_FILE, 'model', new)
                print(f"[XinGeimage] 配置中的已下架模型 {cur} 已自动校正为 {new}")
                return new
    except Exception as e:
        print(f"[XinGeimage] 校正模型配置失败: {e}")
    return None



# 比例 -> size（OpenAI images 格式），同时传 aspect_ratio
ASPECT_SIZE_MAP = {
    '1:1': '1024x1024', '16:9': '1536x1024', '9:16': '1024x1536',
    '4:3': '1024x768', '3:4': '768x1024', '2:3': '768x1152', '3:2': '1152x768',
    '21:9': '1536x672',
}

_DEFAULT_PARAMS = {
    'api_key': '',
    'base_url': _DEFAULT_BASE_URL,
    'model': DEFAULT_MODEL,
    'aspect_ratio': '1:1',
    'output_resolution': '1K',
    'use_reference': True,
    'request_timeout': 120,
    'download_timeout': 300,
    'retry_count': 2,
    'update_manifest_url': 'https://raw.githubusercontent.com/wuxin860960/zzdh-xinge-plugins/main/dist/manifest_image.json?t=1',
}

# ==================== 实时日志缓冲 ====================
_log_buffer = collections.deque(maxlen=1000)
_log_index = 0
_log_lock = threading.Lock()


class _BufferingHandler(logging.Handler):
    def emit(self, record):
        global _log_index
        try:
            msg = self.format(record)
            with _log_lock:
                _log_index += 1
                _log_buffer.append({
                    'index': _log_index,
                    'time': datetime.fromtimestamp(record.created).strftime('%H:%M:%S'),
                    'level': record.levelname,
                    'message': msg,
                })
        except Exception:
            self.handleError(record)


def _setup_logging(name):
    lg = logging.getLogger(name)
    lg.setLevel(logging.INFO)
    lg.handlers = []
    fmt = logging.Formatter('[%(name)s] %(message)s')
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    lg.addHandler(sh)
    bh = _BufferingHandler()
    bh.setFormatter(fmt)
    lg.addHandler(bh)
    return lg


_logger = _setup_logging("image.XinGeAPI")


def _log(msg, level='INFO'):
    up = str(level).upper()
    if up == 'ERROR':
        _logger.error(msg)
    elif up == 'WARNING':
        _logger.warning(msg)
    else:
        _logger.info(msg)


def get_buffered_logs(since_index=0):
    with _log_lock:
        return [e for e in _log_buffer if e['index'] > since_index]


# ==================== SQLite 任务日志 ====================
_plugin_dir = Path(__file__).parent
_TASK_LOG_DB_PATH = _plugin_dir / "xinge_image_task_logs.db"

_STATUS_DISPLAY_MAP = {
    'running': ('运行中', '#FFD600'),
    'generated': ('生成成功', '#4CAF50'),
    'success': ('下载成功', '#4CAF50'),
    'manual_success': ('手动下载成功', '#4CAF50'),
    'failed': ('生成失败', '#FF5252'),
    'no_retry_error': ('生成失败', '#FF5252'),
    'download_failed': ('下载失败', '#42A5F5'),
    'manual_failed': ('下载失败', '#42A5F5'),
}


def _get_status_display(status_key):
    status_key = (status_key or '').lower()
    return _STATUS_DISPLAY_MAP.get(status_key, (status_key or '未知', '#FFFFFF'))


def _init_task_log_db():
    try:
        conn = sqlite3.connect(str(_TASK_LOG_DB_PATH))
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS image_task_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT,
                completed_at TEXT,
                model_display TEXT,
                model_name TEXT,
                prompt TEXT,
                aspect_ratio TEXT,
                image_size TEXT,
                reference_images TEXT,
                base_url TEXT,
                endpoint TEXT,
                task_mode TEXT,
                status TEXT,
                image_url TEXT,
                local_path TEXT,
                error TEXT,
                metadata TEXT
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_image_logs_status ON image_task_logs(status)")
        conn.commit()
    except Exception as err:
        print(f"[TaskLog] 初始化数据库失败: {err}")
    finally:
        if 'conn' in locals():
            conn.close()


def _insert_task_log_entry(entry):
    try:
        conn = sqlite3.connect(str(_TASK_LOG_DB_PATH))
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO image_task_logs (
                created_at, completed_at, model_display, model_name, prompt, aspect_ratio,
                image_size, reference_images, base_url, endpoint, task_mode, status,
                image_url, local_path, error, metadata
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            entry.get('created_at'), entry.get('completed_at'), entry.get('model_display'),
            entry.get('model_name'), entry.get('prompt'), entry.get('aspect_ratio'),
            entry.get('image_size'), entry.get('reference_images'), entry.get('base_url'),
            entry.get('endpoint'), entry.get('task_mode'), entry.get('status'),
            entry.get('image_url'), entry.get('local_path'), entry.get('error'),
            entry.get('metadata'),
        ))
        conn.commit()
        return cur.lastrowid
    except Exception as err:
        print(f"[TaskLog] 写入失败: {err}")
    finally:
        if 'conn' in locals():
            conn.close()
    return None


def _update_task_log_entry(log_id, **fields):
    if not fields or not log_id:
        return
    assignments = [f"{k} = ?" for k in fields]
    values = list(fields.values()) + [log_id]
    try:
        conn = sqlite3.connect(str(_TASK_LOG_DB_PATH))
        cur = conn.cursor()
        cur.execute(f"UPDATE image_task_logs SET {', '.join(assignments)} WHERE id = ?", values)
        conn.commit()
    except Exception as err:
        print(f"[TaskLog] 更新失败: {err}")
    finally:
        if 'conn' in locals():
            conn.close()


def _fetch_task_logs(limit=None, status_filter=None, task_ids=None, require_url=False):
    try:
        conn = sqlite3.connect(str(_TASK_LOG_DB_PATH))
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        query = "SELECT * FROM image_task_logs WHERE 1=1"
        params = []
        if status_filter:
            ph = ','.join(['?'] * len(status_filter))
            query += f" AND status IN ({ph})"
            params.extend(status_filter)
        if task_ids:
            ph = ','.join(['?'] * len(task_ids))
            query += f" AND id IN ({ph})"
            params.extend(task_ids)
        if require_url:
            query += " AND image_url IS NOT NULL AND image_url != ''"
        query += " ORDER BY id DESC"
        if limit:
            query += " LIMIT ?"
            params.append(limit)
        cur.execute(query, params)
        return [dict(row) for row in cur.fetchall()]
    except Exception as err:
        print(f"[TaskLog] 查询失败: {err}")
        return []
    finally:
        if 'conn' in locals():
            conn.close()


def get_recent_task_logs(limit=20, status=None):
    return _fetch_task_logs(limit=limit, status_filter=[status] if status else None)


def _log_task_result(ctx, status, image_url=None, local_path=None, error=None, log_id=None, completed=False):
    fields = {'status': status}
    if image_url is not None:
        fields['image_url'] = image_url
    if local_path is not None:
        fields['local_path'] = local_path
    if error is not None:
        fields['error'] = str(error)[:1000]
    if completed:
        fields['completed_at'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    if log_id:
        _update_task_log_entry(log_id, **fields)
        return log_id
    return _insert_task_log_entry({
        'created_at': ctx.get('created_at') or datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'completed_at': fields.get('completed_at'),
        'model_display': ctx.get('model_display'),
        'model_name': ctx.get('model_name'),
        'prompt': ctx.get('prompt'),
        'aspect_ratio': ctx.get('aspect_ratio'),
        'image_size': ctx.get('image_size'),
        'reference_images': ctx.get('reference_images'),
        'base_url': ctx.get('base_url'),
        'endpoint': ctx.get('endpoint'),
        'task_mode': ctx.get('task_mode'),
        'status': status,
        'image_url': image_url,
        'local_path': local_path,
        'error': fields.get('error'),
        'metadata': ctx.get('metadata'),
    })


_init_task_log_db()
_restore_models_from_cache()
_fix_config_model()
_DEFAULT_PARAMS['model'] = DEFAULT_MODEL

_init = _DEFAULT_PARAMS.copy()
_init.update(load_plugin_config(_PLUGIN_FILE))
_key_status = '已设置' if _init.get('api_key') else '待UI加载'
print(f"[XinGe图片] v{_PLUGIN_VERSION} 初始化完成, API Key: {_key_status}, Base URL: {_init.get('base_url', _DEFAULT_BASE_URL)}")


# ==================== 工具函数 ====================
def _normalize_base_url(url):
    url = str(url or '').strip().rstrip('/')
    if not url:
        url = _DEFAULT_BASE_URL
    for suffix in ('/v1', '/v1beta'):
        if url.endswith(suffix):
            url = url[:-len(suffix)]
    return url


def _mask(value):
    v = str(value or '')
    if len(v) <= 12:
        return '***'
    return v[:8] + '***' + v[-4:]


def _cfg_params():
    p = _DEFAULT_PARAMS.copy()
    p.update(load_plugin_config(_PLUGIN_FILE))
    # 空值兜底：旧配置里 update_manifest_url 为空时，用内置默认值，
    # 避免 UI 保存空字符串后把默认更新地址盖掉
    if not str(p.get('update_manifest_url') or '').strip():
        p['update_manifest_url'] = _DEFAULT_PARAMS['update_manifest_url']
    return p


IMAGE_PROXY = "https://imageproxy.zhongzhuan.chat/api/upload"


def _upload_image_to_host(path, timeout=60):
    try:
        clean = str(path).split('?')[0]
        if not os.path.exists(clean):
            return None
        with open(clean, 'rb') as f:
            resp = _http_post(IMAGE_PROXY, files={'file': (os.path.basename(clean), f)}, timeout=timeout)
        if resp.status_code == 200:
            url = resp.json().get('url')
            if url:
                _log(f"[图床] 上传成功: {url}")
                return url
        _log(f"[图床] 上传返回 HTTP {resp.status_code}", 'WARNING')
    except Exception as e:
        _log(f"[图床] 上传失败: {e}", 'WARNING')
    return None


def _image_to_url(path):
    if not path:
        return None
    s = str(path)
    if s.startswith('http://') or s.startswith('https://'):
        return s
    return _upload_image_to_host(s)


def _save_image_bytes(data, output_dir, viewer_index, suffix=''):
    from PIL import Image
    os.makedirs(output_dir, exist_ok=True)
    img = Image.open(BytesIO(data))
    ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    path = str(Path(output_dir) / f"{int(viewer_index):04d}_xinge_{ts}{suffix}.png")
    img.convert('RGB').save(path, 'PNG')
    _log(f"图片已保存: {path}")
    return path


def _save_image_from_url(url, output_dir, viewer_index, timeout=300):
    headers = {'User-Agent': 'Mozilla/5.0', 'Accept': 'image/*,*/*;q=0.8'}
    resp = _http_get(url, headers=headers, timeout=timeout, stream=True)
    if resp.status_code != 200:
        raise Exception(f"图片下载失败 HTTP {resp.status_code}")
    return _save_image_bytes(resp.content, output_dir, viewer_index)


def _friendly_api_error(status, body):
    """把服务端错误响应转成简洁中文提示；余额不足直接提示，不吐原始 JSON。"""
    msg, code = '', ''
    try:
        obj = json.loads(body) if body else {}
        if isinstance(obj, dict):
            err = obj.get('error')
            if isinstance(err, dict):
                msg = str(err.get('message') or '')
                code = str(err.get('code') or '')
            else:
                msg = str(obj.get('message') or '')
                code = str(obj.get('code') or '')
    except Exception:
        pass
    low = (code + ' ' + msg).lower()
    if '余额不足' in msg or 'insufficient_balance' in low or 'insufficient_quota' in low:
        need = re.search(r'(?:本次需(?:预扣)?|需预扣|需)\s*¥?\s*(\d+(?:\.\d+)?)', msg)
        bal = re.search(r'(?:当前可用|可用余额|本金余额|当前余额|余额)\s*¥?\s*(\d+(?:\.\d+)?)', msg)
        gap = re.search(r'还差\s*¥?\s*(\d+(?:\.\d+)?)', msg)
        parts = []
        if need:
            parts.append('本次需 ¥' + need.group(1))
        if bal:
            parts.append('当前余额 ¥' + bal.group(1))
        if gap:
            parts.append('还差 ¥' + gap.group(1))
        return "NO_RETRY:::余额不足" + ('（' + '，'.join(parts) + '）' if parts else '') + '，请先充值后重试'
    if status == 402:
        return "NO_RETRY:::余额不足，请先充值后重试"
    if status == 400 and 'images/edits' in low and 'generations' in low:
        return "NO_RETRY:::参考图参数不兼容（HTTP 400，不扣费）：请更新插件到最新版后重试"
    if status == 400:
        return f"NO_RETRY:::参数错误（HTTP 400，不扣费）: {msg or body[:200]}"
    if status == 403:
        if msg:
            return f"NO_RETRY:::API 拒绝（HTTP 403）: {msg}"
        return "NO_RETRY:::无权限：IP白名单/模型范围/分组限制（HTTP 403）"
    return f"API 返回 HTTP {status}: {msg or body[:200]}"


def _request_with_retry(method, url, max_retries=3, retry_delay=6, **kwargs):
    for attempt in range(max_retries):
        resp = method(url, **kwargs)
        if resp.status_code == 429 and attempt < max_retries - 1:
            wait = retry_delay * (attempt + 1)
            _log(f"[429限流] 第{attempt + 1}次重试，等待{wait}秒", 'WARNING')
            time.sleep(wait)
            continue
        return resp
    return resp


def _extract_images(data):
    b64s, urls = [], []
    candidates = []
    if isinstance(data, dict):
        for k in ('data', 'images', 'output', 'results'):
            v = data.get(k)
            if isinstance(v, list):
                candidates.extend(v)
            elif isinstance(v, dict):
                candidates.append(v)
        if not candidates:
            candidates = [data]
    elif isinstance(data, list):
        candidates = data

    for item in candidates:
        if not isinstance(item, dict):
            if isinstance(item, str) and item.startswith(('http://', 'https://')):
                urls.append(item)
            continue
        for key in ('b64_json', 'base64', 'image'):
            val = item.get(key)
            if isinstance(val, str) and val and not val.startswith('http'):
                b64s.append(val)
                break
        for key in ('url', 'image_url', 'image'):
            val = item.get(key)
            if isinstance(val, str) and val.startswith(('http://', 'https://')):
                urls.append(val)
                break

    for item in candidates:
        if isinstance(item, dict):
            text = item.get('text') or item.get('content') or ''
            if isinstance(text, str):
                m = re.search(r'data:image/[\w.+-]+;base64,([A-Za-z0-9+/=]+)', text)
                if m:
                    b64s.append(m.group(1))
                for u in re.findall(r'https?://[^\s)\]"\']+', text):
                    if any(ext in u for ext in ('.png', '.jpg', '.jpeg', '.webp')):
                        urls.append(u)
    return b64s, urls


# ==================== 必需函数 ====================
def get_info():
    return {
        "name": "XinGeAPI 图片",
        "description": ("XinGeAPI 生图：gpt-image-2.6/2.5 系列，1K/2K/4K，文生图+图生图，¥0.034/次起（普通用户实际售价）\n"
                        "注意：软件未与任何中转平台达成合作，不对任何中转平台的安全性负责，请谨慎辨别。"),
        "version": _PLUGIN_VERSION,
        "author": "xingeapi.traesite.cn",
    }


def get_params():
    return _cfg_params()


def generate(context):
    prompt = context.get('prompt', '') or ''
    negative_prompt = context.get('negative_prompt', '') or ''
    reference_images = context.get('reference_images', {}) or {}
    output_dir = context.get('output_dir', '') or context.get('project_path', '.') or '.'
    progress_cb = context.get('progress_callback')
    viewer_index = context.get('viewer_index', 0)

    cfg = _cfg_params()
    pp = context.get('plugin_params') or {}
    params = dict(cfg)
    for k in ('api_key', 'base_url', 'model', 'aspect_ratio', 'output_resolution',
              'use_reference', 'request_timeout', 'download_timeout', 'retry_count'):
        if k not in pp or pp[k] in (None, ''):
            pp[k] = params.get(k, _DEFAULT_PARAMS.get(k))
        params[k] = pp[k]
    # 兼容旧键 timeout
    if not params.get('request_timeout'):
        params['request_timeout'] = params.get('timeout') or 120

    api_key = str(params.get('api_key', '')).strip()
    if not api_key:
        raise Exception("PLUGIN_ERROR:::API Key 未设置，请在插件设置中填写 XinGeAPI 密钥（sk-xinge-...）")

    base_url = _normalize_base_url(params.get('base_url'))
    model_name = str(params.get('model') or '').strip()
    if model_name not in MODEL_DB or model_name in _DELISTED_MODELS:
        _fix_config_model()
        model_name = DEFAULT_MODEL
    api_model = MODEL_DB[model_name]['api']

    aspect = str(params.get('aspect_ratio') or '1:1').strip()
    size = ASPECT_SIZE_MAP.get(aspect, '1024x1024')
    output_res = str(params.get('output_resolution') or '1K').strip()
    use_ref = str(params.get('use_reference', True)).lower() not in ('false', '0', 'no', '')
    timeout = int(params.get('request_timeout') or 120)
    dl_timeout = int(params.get('download_timeout') or 300)
    retries = max(1, min(10, int(params.get('retry_count') or 2)))

    full_prompt = prompt
    if negative_prompt:
        full_prompt = f"{prompt}\n避免: {negative_prompt}"

    log_ctx = {
        'created_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'model_display': model_name,
        'model_name': api_model,
        'prompt': full_prompt[:1000],
        'aspect_ratio': aspect,
        'image_size': f"{output_res}/{size}",
        'reference_images': json.dumps(reference_images, ensure_ascii=False, default=str)[:2000] if reference_images else None,
        'base_url': base_url,
        'endpoint': '/v1/images/generations',
        'task_mode': '图生图' if use_ref else '文生图',
        'metadata': json.dumps({'price': MODEL_DB[model_name]['price'], 'resolution': MODEL_DB[model_name]['resolution']}, ensure_ascii=False),
    }
    log_id = _log_task_result(log_ctx, 'running')
    _log(f"[{model_name}] ¥{MODEL_DB[model_name]['price']}/次 · {MODEL_DB[model_name]['resolution']} · 任务#{log_id}")

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": "ZZDH-XinGeImage/2.0",
    }
    payload = {
        "model": api_model,
        "prompt": full_prompt,
        "size": size,
        "aspect_ratio": aspect,
        "output_resolution": output_res,
    }

    try:
        # 图生图：参考图 -> 公网 https 链接
        ref_urls = []
        if use_ref and reference_images:
            vals = []
            if isinstance(reference_images, dict):
                if '参考图片MAP' in reference_images:
                    m = reference_images.get('参考图片MAP') or {}
                    if isinstance(m, dict):
                        vals = [v for _, v in sorted(m.items(), key=lambda x: str(x[0]))]
                else:
                    vals = [v for _, v in sorted(reference_images.items(), key=lambda x: str(x[0]))]
            elif isinstance(reference_images, list):
                vals = reference_images
            for v in vals:
                u = _image_to_url(v)
                if u:
                    ref_urls.append(u)
            if ref_urls:
                # 站点只接受 image_urls；同时传 image 会触发上游误判要求改用不存在的 /v1/images/edits
                payload['image_urls'] = ref_urls
                _log(f"图生图参考素材 {len(ref_urls)} 张（已转公网链接，image_urls）")

        if progress_cb:
            progress_cb("提交生图请求")
        _log(f"请求 {base_url}/v1/images/generations model={api_model} size={size} res={output_res}")

        try:
            resp = _request_with_retry(
                requests.post, f"{base_url}/v1/images/generations",
                headers=headers, json=payload, timeout=timeout,
                max_retries=retries,
            )
        except Exception as e:
            raise Exception(f"PLUGIN_ERROR:::请求失败: {e}")

        if resp.status_code != 200:
            body = resp.text[:500]
            _log(f"HTTP {resp.status_code}: {body}", 'ERROR')
            if resp.status_code == 401:
                raise Exception("PLUGIN_ERROR:::API Key 无效/过期/额度用尽（HTTP 401）")
            raise Exception(_friendly_api_error(resp.status_code, body))

        cost = resp.headers.get('X-Xinge-Cost', '')
        if cost:
            _log(f"本次费用: ¥{cost}")

        try:
            data = resp.json()
        except Exception:
            raise Exception("NO_RETRY:::API 返回的不是合法 JSON")

        if isinstance(data, dict) and data.get('error'):
            err = data['error']
            msg = err.get('message') if isinstance(err, dict) else str(err)
            raise Exception(f"NO_RETRY:::API 错误: {msg}")

        b64s, urls = _extract_images(data)
        _log(f"解析结果: base64={len(b64s)} url={len(urls)}")
        if not b64s and not urls:
            raise Exception("NO_RETRY:::API 未返回有效图片")

        all_urls = urls[:]
        if progress_cb:
            progress_cb("下载图片", 80)

        results = []
        for b64 in b64s:
            try:
                results.append(_save_image_bytes(base64.b64decode(b64), output_dir, viewer_index))
            except Exception as e:
                _log(f"base64 图片保存失败: {e}", 'WARNING')
        for u in urls:
            try:
                results.append(_save_image_from_url(u, output_dir, viewer_index, timeout=dl_timeout))
            except Exception as e:
                _log(f"URL 图片下载失败: {e}", 'WARNING')

        if not results:
            raise Exception("NO_RETRY:::图片下载/解码全部失败")

        _log_task_result(log_ctx, 'success', image_url=(all_urls[0] if all_urls else None),
                         local_path=results[0], log_id=log_id, completed=True)
        if progress_cb:
            progress_cb("完成", 100)
        _log(f"生成完成，共 {len(results)} 张 · 任务#{log_id}")
        return results

    except Exception as e:
        msg = str(e)
        status = 'no_retry_error' if msg.startswith('NO_RETRY:::') else 'failed'
        _log_task_result(log_ctx, status, error=msg, log_id=log_id, completed=True)
        raise


def download_images_from_logs(task_ids=None, status_filter=None, output_dir=None, limit=None, download_timeout=300):
    logs = _fetch_task_logs(limit=limit, status_filter=status_filter, task_ids=task_ids, require_url=True)
    if not logs:
        return []
    out = output_dir or str(_plugin_dir / "downloads")
    os.makedirs(out, exist_ok=True)
    results = []
    for log in logs:
        lid = log.get('id')
        url = log.get('image_url')
        try:
            path = _save_image_from_url(url, out, lid)
            _update_task_log_entry(lid, status='manual_success', local_path=path,
                                   completed_at=datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
            results.append({'id': lid, 'status': 'success', 'message': path})
        except Exception as e:
            _update_task_log_entry(lid, status='manual_failed', error=str(e)[:500])
            results.append({'id': lid, 'status': 'failed', 'message': str(e)})
    return results


def _compute_sha256(file_path):
    h = hashlib.sha256()
    with open(file_path, 'rb') as f:
        for chunk in iter(lambda: f.read(8192), b''):
            h.update(chunk)
    return h.hexdigest()


def _parse_version(text):
    return [int(x) for x in re.findall(r'\d+', str(text or ''))]


def _is_newer_version(remote, local):
    return _parse_version(remote) > _parse_version(local)


def _fetch_with_retry(url, timeouts=(10, 10)):
    """短超时多次重试；返回 response，全部失败抛最后一个异常。"""
    last = None
    for i, to in enumerate(timeouts):
        try:
            r = _http_get(url, timeout=to,
                             headers={'User-Agent': 'ZZDH-XinGe-Plugin/2.6'})
            r.raise_for_status()
            return r
        except Exception as e:
            last = e
            if i < len(timeouts) - 1:
                time.sleep(0.4)
    raise last


def _contents_api_url(raw_url):
    """raw.githubusercontent.com 地址 -> api.github.com contents 地址（备用通道）。"""
    m = re.search(
        r'raw\.githubusercontent\.com/([^/]+)/([^/]+)/(?:main|master)/(.+?)(?:\?|$)',
        str(raw_url or ''))
    if m:
        return f'https://api.github.com/repos/{m.group(1)}/{m.group(2)}/contents/{m.group(3)}'
    return ''


def _decode_contents_json(resp):
    """api.github.com contents 返回 base64；raw 返回原文。统一解析为 dict。"""
    try:
        obj = resp.json()
        if isinstance(obj, dict) and 'content' in obj and obj.get('encoding') == 'base64':
            return json.loads(base64.b64decode(obj['content']).decode('utf-8'))
        return obj
    except Exception:
        return json.loads(resp.text)


def _fetch_manifest(url):
    """并发竞速：raw 直链 与 api.github.com 同时发，谁先成功用谁。
    一轮失败后再并发重试一轮。最坏约 20 秒，正常 2-5 秒。"""
    api = _contents_api_url(url)
    candidates = [url] + ([api] if api else [])
    for _round in range(2):
        results = [None] * len(candidates)
        errors = []

        def _worker(idx, u):
            try:
                results[idx] = _decode_contents_json(
                    _fetch_with_retry(u, (10,)))
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=_worker, args=(i, u), daemon=True)
                   for i, u in enumerate(candidates)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=12)
        # 收集所有成功结果，取版本号最高的（raw CDN 可能缓存旧清单）
        valid = [r for r in results if isinstance(r, dict) and r.get('version')]
        if valid:
            best = max(valid, key=lambda r: _parse_version(r.get('version')))
            return best
    raise errors[0] if errors else RuntimeError('更新清单获取失败')


_IMAGE_MODEL_HINTS = ('image', 'img', 'flux', 'seedream', 'dall-e', 'midjourney', 'pic')


def _is_image_model(mid):
    """只保留图片模型：内置已收录的 + 名字带图片关键词的。"""
    if mid in MODEL_DB:
        return True
    low = str(mid).lower()
    return any(hint in low for hint in _IMAGE_MODEL_HINTS)


def _site_origin():
    params = _cfg_params() if '_cfg_params' in globals() else get_params()
    base = str(params.get('base_url') or _DEFAULT_BASE_URL).strip().rstrip('/')
    return re.sub(r'/v1(?:/.*)?$', '', base), base


def _catalog_price(pricing):
    """把站内 pricing 数组转成 (数值, 计费单位, 展示文案)。"""
    rows = pricing or [{'label': '按量计费', 'val': '以账单为准', 'unit': ''}]
    main = rows[0]
    m = re.search(r'[\d.]+', str(main.get('val', '')))
    price = float(m.group()) if m else 0.0
    unit = str(main.get('unit', '')).replace(' ', '').lstrip('/')
    bill = next((u for u in ('条', '秒', '次') if u in unit), '次')
    val = str(main.get('val', '')).strip()
    val = val if val.startswith('¥') else '¥' + val
    if len(rows) == 1:
        text = f"{val}/{bill}"
    else:
        parts = []
        for r in rows:
            rv = str(r.get('val', '')).strip()
            rv = rv if rv.startswith('¥') else '¥' + rv
            ru = str(r.get('unit', '')).replace(' ', '').lstrip('/')
            parts.append(f"{str(r.get('label', '')).strip()} {rv}/{ru}")
        text = ' · '.join(parts)
    return price, bill, text


def _catalog_row_to_model(m):
    name = str(m.get('name') or '')
    price, bill, ptext = _catalog_price(m.get('pricing'))
    is_s = name.startswith('s-')
    pdesc = ptext if is_s else '1K/2K/4K 均 ¥' + str(price)
    return {
        'name': name, 'api': name, 'vendor': m.get('vendor') or 'OpenAI',
        'price': price, 'priceText': ptext, 'priceType': bill,
        'resolution': pdesc,
        'desc': ('原生图片 · ' if is_s else '1K/2K/4K 均一价 · ') + pdesc,
        'source': 'catalog',
    }


def _fetch_models_from_catalog():
    """从站点 /api/catalog 拉实时图片模型（含普通用户实际售价与上下架状态）。"""
    origin, _ = _site_origin()
    resp = _http_get(origin + '/api/catalog', timeout=20)
    resp.raise_for_status()
    cat = resp.json()
    if not cat.get('ok') or not isinstance(cat.get('models'), list):
        raise RuntimeError('模型目录格式无效')
    rows = [m for m in cat['models']
            if m.get('kind') == 'image' and m.get('visible') is not False and m.get('on') is not False]
    return rows


def _key_allowed_ids(key, base):
    """取当前 Key 在 /v1/models 可见的模型 ID 集合；失败返回 None。"""
    if not key:
        return None
    try:
        resp = _http_get(
            base + '/v1/models',
            headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'},
            timeout=20,
        )
        resp.raise_for_status()
        data = resp.json()
        rows = data.get('data') if isinstance(data, dict) else data
        ids = {str(r.get('id') if isinstance(r, dict) else r) for r in (rows or [])}
        return ids or None
    except Exception:
        return None


def _fetch_models_from_api():
    """优先实时目录，失败退回 /v1/models + 内置表。返回 (模型行列表, 错误信息, 附加信息)。"""
    try:
        rows = _fetch_models_from_catalog()
        params = _cfg_params() if '_cfg_params' in globals() else get_params()
        origin, base = _site_origin()
        allowed = _key_allowed_ids(str(params.get('api_key') or '').strip(), base)
        key_filtered = False
        if allowed:
            hit = [m for m in rows if str(m.get('name')) in allowed]
            if hit:
                rows = hit
                key_filtered = True
        models = [_catalog_row_to_model(m) for m in rows]
        if models:
            return models, None, {'source': 'catalog', 'key_filtered': key_filtered}
    except Exception:
        pass
    # 兜底：旧 /v1/models 过滤
    params = _cfg_params() if '_cfg_params' in globals() else get_params()
    key = str(params.get('api_key') or '').strip()
    _, base = _site_origin()
    if not key:
        return None, '实时目录获取失败，且未填写 API Key', {}
    try:
        resp = _http_get(
            base + '/v1/models',
            headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'},
            timeout=25,
        )
        resp.raise_for_status()
        data = resp.json()
        rows = data.get('data') if isinstance(data, dict) else data
        models = []
        for row in (rows or []):
            mid = str(row.get('id') if isinstance(row, dict) else row)
            if mid and _is_image_model(mid):
                cfg = MODEL_DB.get(mid)
                if cfg:
                    models.append({'name': mid, **cfg})
        if not models:
            return None, '接口未返回可用图片模型（请检查 Key 的模型分组/范围）', {}
        return models, None, {'source': 'models_fallback', 'key_filtered': False}
    except Exception as e:
        return None, f'拉取模型失败: {e}', {}



def _check_update_available():
    manifest_url = str(_cfg_params().get('update_manifest_url') or '').strip()
    if not manifest_url:
        return {'ok': True, 'has_update': False,
                'message': f'当前版本 v{_PLUGIN_VERSION}，未配置更新清单地址，无需更新'}
    try:
        # 破 CDN 缓存：追加/替换时间戳参数，确保每次检查拿到最新清单
        sep = '&' if '?' in manifest_url else '?'
        manifest_url = re.sub(r'([?&])t=[^&]*', r'\1t=', manifest_url) if 't=' in manifest_url else manifest_url + sep + 't='
        manifest_url = manifest_url + str(int(time.time()))
        info = _fetch_manifest(manifest_url)
        remote = str(info.get('version') or '')
        if not remote:
            return {'ok': False, 'error': '更新清单缺少 version 字段'}
        if _is_newer_version(remote, _PLUGIN_VERSION):
            return {'ok': True, 'has_update': True, 'local_version': _PLUGIN_VERSION,
                    'remote_version': remote, 'changelog': info.get('changelog', ''),
                    'download_url': info.get('download_url', ''), 'sha256': info.get('sha256', '')}
        return {'ok': True, 'has_update': False, 'message': f'已是最新版本 v{_PLUGIN_VERSION}'}
    except Exception as e:
        return {'ok': False, 'error': f'检查更新失败: {e}'}



def _execute_update(download_url, expected_sha256=''):
    if not download_url:
        return {'ok': False, 'error': '更新清单未提供下载地址'}
    tmp_zip = _plugin_dir / "_xinge_update_tmp.zip"
    try:
        try:
            data = _fetch_with_retry(download_url, (30, 60, 90)).content
        except Exception:
            api = _contents_api_url(download_url)
            if not api:
                raise
            obj = _fetch_with_retry(api, (30, 60)).json()
            data = base64.b64decode(obj['content'])
        tmp_zip.write_bytes(data)
        if expected_sha256 and _compute_sha256(tmp_zip).lower() != str(expected_sha256).lower():
            return {'ok': False, 'error': '更新包 SHA256 校验失败'}
        with zipfile.ZipFile(tmp_zip) as zf:
            zf.extractall(str(_plugin_dir))
        return {'ok': True, 'message': '更新成功，请重启字字动画'}
    except Exception as e:
        return {'ok': False, 'error': f'更新失败: {e}'}
    finally:
        try:
            if tmp_zip.exists():
                tmp_zip.unlink()
        except Exception:
            pass




# ==================== 主动更新通知（准推送） ====================
import subprocess as _subprocess

_UPDATE_STATE_FILE = _plugin_dir / '.xinge_update_state.json'
_AUTO_UPDATE_INTERVAL = 600   # 后台每 10 分钟检查一次 GitHub 清单
_NOTIFY_COOLDOWN = 86400      # 同一版本 24 小时内不重复弹通知
_AUTO_UPDATE_THREAD_STARTED = False


def _read_update_state():
    try:
        if _UPDATE_STATE_FILE.exists():
            return json.loads(_UPDATE_STATE_FILE.read_text(encoding='utf-8')) or {}
    except Exception:
        pass
    return {}


def _write_update_state(obj):
    try:
        _UPDATE_STATE_FILE.write_text(json.dumps(obj, ensure_ascii=False), encoding='utf-8')
    except Exception:
        pass


def _notify_enabled():
    try:
        v = get_params().get('desktop_notify', True)
    except Exception:
        v = True
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() not in ('0', 'false', 'off', 'no', '关闭')


def _xml_text(s):
    return (str(s or '').replace('&', '&amp;').replace('<', '&lt;')
            .replace('>', '&gt;').replace('"', '&quot;').replace("'", '&apos;'))


def _show_desktop_toast(title, message):
    """Win10/11 系统通知；静默无黑窗，任何异常都不影响插件。"""
    try:
        if os.name != 'nt':
            return False
        xml = ('<toast><visual><binding template="ToastGeneric">'
               '<text>' + _xml_text(title) + '</text>'
               '<text>' + _xml_text(message) + '</text>'
               '</binding></visual></toast>')
        ps = (
            "[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime] | Out-Null; "
            "[Windows.UI.Notifications.ToastNotification,Windows.UI.Notifications,ContentType=WindowsRuntime] | Out-Null; "
            "[Windows.Data.Xml.Dom.XmlDocument,Windows.Data.Xml.Dom,ContentType=WindowsRuntime] | Out-Null; "
            "$xml = '" + xml + "'; "
            "$doc = New-Object Windows.Data.Xml.Dom.XmlDocument; $doc.LoadXml($xml); "
            "$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe'; "
            "$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app); "
            "$toast = New-Object Windows.UI.Notifications.ToastNotification($doc); "
            "$notifier.Show($toast)"
        )
        flags = getattr(_subprocess, 'CREATE_NO_WINDOW', 0)
        _subprocess.Popen(
            ['powershell', '-NoProfile', '-NonInteractive', '-WindowStyle', 'Hidden', '-Command', ps],
            creationflags=flags,
            stdout=_subprocess.DEVNULL, stderr=_subprocess.DEVNULL,
        )
        return True
    except Exception:
        return False


def _auto_update_check(force=False):
    st = _read_update_state()
    now = time.time()
    if not force and now - float(st.get('checked_at') or 0) < _AUTO_UPDATE_INTERVAL:
        return st
    res = _check_update_available()
    st = {'checked_at': now, 'local_version': _PLUGIN_VERSION, 'has_update': False,
          'notified_version': st.get('notified_version', ''),
          'notified_at': st.get('notified_at', 0)}
    if res.get('ok') and res.get('has_update'):
        for k in ('remote_version', 'changelog', 'download_url', 'sha256'):
            st[k] = res.get(k)
        st['has_update'] = True
        remote = str(st.get('remote_version') or '')
        last_ver = str(st.get('notified_version') or '')
        last_at = float(st.get('notified_at') or 0)
        if _notify_enabled() and remote and (last_ver != remote or now - last_at > _NOTIFY_COOLDOWN):
            _show_desktop_toast(
                f"XinGeAPI图片插件有新版本 v{remote}",
                f'当前 v{_PLUGIN_VERSION} → v{remote}，打开插件设置点「立即更新」',
            )
            st['notified_version'] = remote
            st['notified_at'] = now
    _write_update_state(st)
    return st


def _auto_update_loop():
    time.sleep(5)
    while True:
        try:
            _auto_update_check()
        except Exception:
            pass
        time.sleep(_AUTO_UPDATE_INTERVAL)


def _start_auto_update():
    global _AUTO_UPDATE_THREAD_STARTED
    if _AUTO_UPDATE_THREAD_STARTED:
        return
    _AUTO_UPDATE_THREAD_STARTED = True
    threading.Thread(target=_auto_update_loop, name='XinGeAutoUpdate', daemon=True).start()


def handle_action(action, data=None):
    if data is None:
        data = {}
    if action == 'open_live_logs':
        return {'ok': True, 'open_page': 'live_log.html'}
    elif action == 'open_task_logs':
        return {'ok': True, 'open_page': 'task_log.html'}
    elif action == 'get_task_logs':
        logs = get_recent_task_logs(limit=int(data.get('limit', 200)), status=data.get('status'))
        for log in logs:
            display, color = _get_status_display(log.get('status', ''))
            log['status_display'] = display
            log['status_color'] = color
        return {'ok': True, 'logs': logs}
    elif action == 'download_images':
        task_ids = data.get('task_ids', [])
        if not task_ids:
            return {'ok': False, 'error': '未选择任务'}
        return {'ok': True, 'results': download_images_from_logs(task_ids=task_ids)}
    elif action == 'get_logs':
        return {'ok': True, 'logs': get_buffered_logs(data.get('since_index', 0))}
    elif action == 'get_announcement':
        return {'ok': True, 'content': _BUILTIN_ANNOUNCEMENT}
    elif action == 'get_models':
        return {'ok': True, 'models': [{'name': k, **v} for k, v in MODEL_DB.items()]}
    elif action == 'refresh_models':
        models, err, extra = _fetch_models_from_api()
        if err:
            return {'ok': False, 'error': err}
        new_count = sum(1 for m in models if m.get('name') not in MODEL_DB)
        _save_models_cache(models)
        _restore_models_from_cache()
        _fix_config_model()
        _DEFAULT_PARAMS['model'] = DEFAULT_MODEL
        return {'ok': True, 'models': models, 'count': len(models), 'default_model': DEFAULT_MODEL,
                'new_count': new_count,
                'source': extra.get('source', 'catalog'),
                'key_filtered': bool(extra.get('key_filtered'))}
    elif action == 'get_defaults':
        return {'ok': True, 'params': _DEFAULT_PARAMS}
    elif action == 'check_update':
        res = _check_update_available()
        if res.get('ok') and not res.get('error'):
            _write_update_state({'checked_at': time.time(), 'local_version': _PLUGIN_VERSION,
                                 'has_update': bool(res.get('has_update')),
                                 'remote_version': res.get('remote_version', ''),
                                 'changelog': res.get('changelog', ''),
                                 'download_url': res.get('download_url', ''),
                                 'sha256': res.get('sha256', '')})
        return res
    elif action == 'get_update_state':
        st = _auto_update_check()
        st['local_version'] = _PLUGIN_VERSION
        return {'ok': True, **st}
    elif action == 'do_update':
        return _execute_update(data.get('download_url', ''), data.get('sha256', ''))
    return {'ok': False, 'error': f'未知动作: {action}'}

_start_auto_update()
