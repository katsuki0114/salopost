from flask import Flask, request, jsonify, render_template
from flask_cors import CORS
import json, os, time, threading, logging
from pathlib import Path
from datetime import datetime
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
import pytz

app = Flask(__name__)
CORS(app)

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

DATA_DIR       = Path('data')
DATA_DIR.mkdir(exist_ok=True)
CONFIG_FILE    = DATA_DIR / 'config.json'
EXTRACTED_FILE = DATA_DIR / 'extracted.json'
ROTATION_FILE  = DATA_DIR / 'rotation.json'
DRAFTS_FILE    = DATA_DIR / 'drafts.json'

def load_json(path, default):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except:
        return default

def save_json(path, data):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def load_config():
    return load_json(CONFIG_FILE, {})

def save_config_file(data):
    save_json(CONFIG_FILE, data)

# ===== ステータス =====
status = {'running': False, 'message': '', 'progress': 0, 'phase': '', 'result': None, 'current_stylist': ''}

# ===== ローテーション =====
def get_rotation():
    return load_json(ROTATION_FILE, {'style_index': 0, 'draft_index': 0, 'last_run': None})

def save_rotation(data):
    save_json(ROTATION_FILE, data)

# ===== ルート =====
@app.route('/')
def home():
    return render_template('index.html')

# ===== 設定 =====
@app.route('/api/config', methods=['GET'])
def get_config():
    c = load_config()
    return jsonify({'ok': True, 'config': {k: v for k, v in c.items() if k != 'password'}})

@app.route('/api/config', methods=['POST'])
def post_config():
    data = request.json or {}
    existing = load_config()
    existing.update(data)
    save_config_file(existing)
    return jsonify({'ok': True})

# ===== 接続テスト =====
@app.route('/api/test', methods=['POST'])
def test_connection():
    config = load_config()
    if not config.get('email') or not config.get('password'):
        return jsonify({'ok': False, 'message': 'サロンボードのIDとパスワードを先に設定してください'})
    try:
        from bot import SalonBot
        bot = SalonBot(config)
        ok = bot.login()
        bot.stop()
        return jsonify({'ok': ok, 'message': '✅ 接続成功！' if ok else '❌ ログイン失敗。IDとパスワードを確認してください。'})
    except Exception as e:
        return jsonify({'ok': False, 'message': f'エラー: {str(e)}'})

# ===== ステータス =====
@app.route('/api/status', methods=['GET'])
def get_status():
    return jsonify(status)

# ===== 情報抽出 =====
@app.route('/api/extract', methods=['POST'])
def extract():
    if status['running']:
        return jsonify({'ok': False, 'message': '現在処理中です'})
    config = load_config()
    if not config.get('email') or not config.get('password'):
        return jsonify({'ok': False, 'message': 'まず設定からIDとパスワードを入力してください'})
    t = threading.Thread(target=_extract_thread, args=(config,))
    t.start()
    return jsonify({'ok': True})

def _extract_thread(config):
    status.update({'running': True, 'progress': 0, 'message': 'サロンボードにログイン中…', 'phase': 'extract', 'result': None})
    try:
        from bot import SalonBot
        bot = SalonBot(config)
        if not bot.login():
            status.update({'message': 'ログイン失敗', 'running': False})
            return
        status.update({'message': 'スタイリスト情報を取得中…', 'progress': 20})
        stylists = bot.extract_stylists()
        status.update({'message': 'スタイル写真を取得中…', 'progress': 50})
        styles = bot.extract_styles()
        status.update({'message': 'ブログ一覧を取得中…', 'progress': 75})
        blogs = bot.extract_blogs()
        bot.stop()
        result = {'stylists': stylists, 'styles': styles, 'blogs': blogs, 'extracted_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
        save_json(EXTRACTED_FILE, result)
        save_rotation({'style_index': 0, 'draft_index': 0, 'last_run': None})
        config['stylists'] = stylists
        save_config_file(config)
        status.update({'message': f'✅ 完了！スタイリスト{len(stylists)}名・スタイル{len(styles)}件・ブログ{len(blogs)}件', 'progress': 100, 'result': result})
    except Exception as e:
        status.update({'message': f'エラー: {str(e)}', 'progress': 0})
        log.error(f'抽出エラー: {e}')
    finally:
        time.sleep(2)
        status['running'] = False

# ===== 抽出済みデータ =====
@app.route('/api/extracted', methods=['GET'])
def get_extracted():
    data = load_json(EXTRACTED_FILE, None)
    return jsonify({'ok': bool(data), 'data': data})

# ===== ローテーション情報 =====
@app.route('/api/rotation', methods=['GET'])
def get_rotation_api():
    rot = get_rotation()
    extracted = load_json(EXTRACTED_FILE, {})
    styles = extracted.get('styles', [])
    drafts = [d for d in load_json(DRAFTS_FILE, []) if d.get('status') == '未投稿']
    return jsonify({
        'ok': True,
        'rotation': rot,
        'total_styles': len(styles),
        'total_drafts': len(drafts),
        'next_style': styles[rot['style_index'] % len(styles)]['name'] if styles else None,
        'next_draft': drafts[rot['draft_index'] % len(drafts)]['title'] if drafts else None,
    })

# ===== 毎日自動投稿 =====
def run_daily_auto_post():
    log.info('🔄 自動投稿開始')
    if status['running']:
        log.info('処理中のためスキップ')
        return
    config = load_config()
    if not config.get('email') or not config.get('password'):
        log.warning('ログイン情報未設定のためスキップ')
        return
    extracted = load_json(EXTRACTED_FILE, {})
    styles   = extracted.get('styles', [])
    stylists = extracted.get('stylists', config.get('stylists', []))
    drafts   = [d for d in load_json(DRAFTS_FILE, []) if d.get('status') == '未投稿']
    max_per  = config.get('max_per_stylist', 10)
    interval = config.get('interval_sec', 5)
    rot      = get_rotation()
    items    = []
    for stylist in stylists:
        for i in range(max_per):
            if not styles: break
            idx = (rot['style_index'] + i) % len(styles)
            s = styles[idx]
            items.append({'type': 'style', 'style_name': s.get('name', ''), 'stylist': stylist.get('sb_name', ''), 'comment': s.get('comment', ''), 'menu': s.get('menu', '')})
        if drafts:
            idx = rot['draft_index'] % len(drafts)
            d = drafts[idx]
            items.append({'type': 'blog', 'title': d.get('title', ''), 'body': d.get('body', ''), 'category': d.get('category', 'おすすめスタイル'), 'stylist': stylist.get('sb_name', ''), 'draft_id': d.get('id', '')})
    if not items:
        log.info('投稿コンテンツなし')
        return
    rot['style_index'] = (rot['style_index'] + max_per) % max(len(styles), 1)
    rot['draft_index'] = (rot['draft_index'] + 1) % max(len(drafts), 1)
    rot['last_run'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    save_rotation(rot)
    t = threading.Thread(target=_run_items_thread, args=(config, items, interval))
    t.start()

def _run_items_thread(config, items, interval):
    status.update({'running': True, 'progress': 0, 'message': 'ログイン中…', 'phase': 'auto_post'})
    try:
        from bot import SalonBot
        bot = SalonBot(config)
        if not bot.login():
            status.update({'message': 'ログイン失敗', 'running': False})
            return
        total = len(items)
        success = 0
        for i, item in enumerate(items):
            label = item.get('title') or item.get('style_name', '')
            status.update({'message': f'投稿中 ({i+1}/{total})：{label}', 'progress': int((i+1)/total*100), 'current_stylist': item.get('stylist', '')})
            if item.get('type') == 'blog':
                ok = bot.post_blog(item)
                if ok and item.get('draft_id'):
                    drafts = load_json(DRAFTS_FILE, [])
                    for d in drafts:
                        if d['id'] == item['draft_id']: d['status'] = '投稿済み'
                    save_json(DRAFTS_FILE, drafts)
            else:
                ok = bot.post_style(item)
            if ok: success += 1
            if i < total - 1: time.sleep(interval)
        bot.stop()
        status.update({'message': f'✅ 完了！{success}/{total}件投稿しました', 'progress': 100})
        log.info(f'自動投稿完了: {success}/{total}件')
    except Exception as e:
        status.update({'message': f'エラー: {str(e)}'})
        log.error(f'投稿エラー: {e}')
    finally:
        time.sleep(3)
        status['running'] = False

# ===== 手動実行 =====
@app.route('/api/run-all', methods=['POST'])
def run_all():
    if status['running']:
        return jsonify({'ok': False, 'message': '現在処理中です'})
    t = threading.Thread(target=run_daily_auto_post)
    t.start()
    return jsonify({'ok': True, 'message': '投稿を開始しました'})

# ===== 個別投稿 =====
@app.route('/api/post-style', methods=['POST'])
def post_style():
    if status['running']: return jsonify({'ok': False, 'message': '現在処理中です'})
    t = threading.Thread(target=_run_items_thread, args=(load_config(), [request.json], 5))
    t.start()
    return jsonify({'ok': True})

@app.route('/api/post-blog', methods=['POST'])
def post_blog():
    if status['running']: return jsonify({'ok': False, 'message': '現在処理中です'})
    t = threading.Thread(target=_run_items_thread, args=(load_config(), [request.json], 5))
    t.start()
    return jsonify({'ok': True})

# ===== 下書き =====
@app.route('/api/drafts', methods=['GET'])
def get_drafts():
    return jsonify(load_json(DRAFTS_FILE, []))

@app.route('/api/drafts', methods=['POST'])
def add_draft():
    drafts = load_json(DRAFTS_FILE, [])
    data = {**request.json, 'id': f'd_{int(time.time())}', 'status': '未投稿', 'created_at': datetime.now().isoformat()}
    drafts.append(data)
    save_json(DRAFTS_FILE, drafts)
    return jsonify({'ok': True, 'draft': data})

@app.route('/api/drafts/<did>', methods=['PUT'])
def update_draft(did):
    drafts = load_json(DRAFTS_FILE, [])
    for d in drafts:
        if d['id'] == did: d.update(request.json)
    save_json(DRAFTS_FILE, drafts)
    return jsonify({'ok': True})

@app.route('/api/drafts/<did>', methods=['DELETE'])
def delete_draft(did):
    save_json(DRAFTS_FILE, [d for d in load_json(DRAFTS_FILE, []) if d['id'] != did])
    return jsonify({'ok': True})

# ===== スケジュール =====
@app.route('/api/schedule', methods=['GET'])
def get_schedule():
    config = load_config()
    return jsonify({'post_time': config.get('post_time', '10:00'), 'max_per_stylist': config.get('max_per_stylist', 10), 'interval_sec': config.get('interval_sec', 5), 'auto_enabled': config.get('auto_enabled', True)})

@app.route('/api/schedule', methods=['POST'])
def save_schedule():
    config = load_config()
    config.update(request.json or {})
    save_config_file(config)
    update_scheduler()
    return jsonify({'ok': True})

# ===== スケジューラー =====
scheduler = BackgroundScheduler(timezone=pytz.timezone('Asia/Tokyo'))

def update_scheduler():
    config = load_config()
    post_time = config.get('post_time', '10:00')
    hour, minute = map(int, post_time.split(':'))
    scheduler.remove_all_jobs()
    if config.get('auto_enabled', True):
        scheduler.add_job(run_daily_auto_post, CronTrigger(hour=hour, minute=minute, timezone=pytz.timezone('Asia/Tokyo')), id='daily_post')
        log.info(f'✅ スケジューラー設定: 毎日 {post_time} に自動投稿')

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    update_scheduler()
    scheduler.start()
    log.info(f'🚀 HP自動化ラボ起動 → http://localhost:{port}')
    try:
        app.run(host='0.0.0.0', port=port, debug=False)
    finally:
        scheduler.shutdown()
