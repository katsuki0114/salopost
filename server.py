from flask import Flask, request, jsonify, render_template
from flask_cors import CORS
import json, os, time, threading, logging
from pathlib import Path

app = Flask(__name__)
CORS(app)

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

DATA_DIR = Path('data')
DATA_DIR.mkdir(exist_ok=True)
CONFIG_FILE = DATA_DIR / 'config.json'

def load_config():
    if CONFIG_FILE.exists():
        with open(CONFIG_FILE, encoding='utf-8') as f:
            return json.load(f)
    return {}

def save_config_file(data):
    with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

# ステータス管理
status = {
    'running': False,
    'message': '',
    'progress': 0,
    'phase': '',
    'result': None
}

@app.route('/')
def home():
    return render_template('index.html')

# 設定取得
@app.route('/api/config', methods=['GET'])
def get_config():
    c = load_config()
    safe = {k: v for k, v in c.items() if k != 'password'}
    return jsonify({'ok': True, 'config': safe})

# 設定保存
@app.route('/api/config', methods=['POST'])
def post_config():
    data = request.json or {}
    existing = load_config()
    existing.update(data)
    save_config_file(existing)
    return jsonify({'ok': True})

# 接続テスト
@app.route('/api/test', methods=['POST'])
def test_connection():
    config = load_config()
    if not config.get('email') or not config.get('password'):
        return jsonify({'ok': False, 'message': 'メールアドレスとパスワードを先に設定してください'})
    try:
        from bot import SalonBot
        bot = SalonBot(config)
        ok = bot.login()
        bot.stop()
        return jsonify({
            'ok': ok,
            'message': '✅ 接続成功！サロンボードにログインできました' if ok else '❌ ログイン失敗。ID・パスワードを確認してください。'
        })
    except Exception as e:
        return jsonify({'ok': False, 'message': f'エラー: {str(e)}'})

# ステータス確認
@app.route('/api/status', methods=['GET'])
def get_status():
    return jsonify(status)

# 情報抽出
@app.route('/api/extract', methods=['POST'])
def extract():
    if status['running']:
        return jsonify({'ok': False, 'message': '現在処理中です'})
    config = load_config()
    if not config.get('email') or not config.get('password'):
        return jsonify({'ok': False, 'message': 'まず設定からサロンボードのログイン情報を入力してください'})
    t = threading.Thread(target=_extract_thread, args=(config,))
    t.start()
    return jsonify({'ok': True, 'message': '抽出を開始しました'})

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

        # 結果を保存
        result = {
            'stylists': stylists,
            'styles': styles[:30],
            'blogs': blogs[:30],
            'extracted_at': time.strftime('%Y-%m-%d %H:%M:%S')
        }
        with open(DATA_DIR / 'extracted.json', 'w', encoding='utf-8') as f:
            json.dump(result, f, ensure_ascii=False, indent=2)

        # スタイリストをconfigに保存
        config['stylists'] = stylists
        save_config_file(config)

        status.update({
            'message': f'完了！スタイリスト{len(stylists)}名・スタイル{len(styles)}件・ブログ{len(blogs)}件を取得しました',
            'progress': 100,
            'result': result
        })
        log.info(f'抽出完了: スタイリスト{len(stylists)}名 スタイル{len(styles)}件 ブログ{len(blogs)}件')

    except Exception as e:
        status.update({'message': f'エラー: {str(e)}', 'progress': 0})
        log.error(f'抽出エラー: {e}')
    finally:
        time.sleep(2)
        status['running'] = False

# 抽出済みデータ取得
@app.route('/api/extracted', methods=['GET'])
def get_extracted():
    path = DATA_DIR / 'extracted.json'
    if path.exists():
        with open(path, encoding='utf-8') as f:
            return jsonify({'ok': True, 'data': json.load(f)})
    return jsonify({'ok': False, 'data': None})

# スタイル投稿
@app.route('/api/post-style', methods=['POST'])
def post_style():
    if status['running']:
        return jsonify({'ok': False, 'message': '現在処理中です'})
    config = load_config()
    data = request.json or {}
    t = threading.Thread(target=_post_style_thread, args=(config, data))
    t.start()
    return jsonify({'ok': True, 'message': '投稿を開始しました'})

def _post_style_thread(config, data):
    status.update({'running': True, 'progress': 0, 'message': 'サロンボードにログイン中…', 'phase': 'post'})
    try:
        from bot import SalonBot
        bot = SalonBot(config)
        if not bot.login():
            status.update({'message': 'ログイン失敗', 'running': False})
            return
        status.update({'message': 'スタイルを投稿中…', 'progress': 50})
        ok = bot.post_style(data)
        bot.stop()
        status.update({
            'message': '✅ スタイルを投稿しました！' if ok else '❌ 投稿失敗',
            'progress': 100
        })
    except Exception as e:
        status.update({'message': f'エラー: {str(e)}'})
    finally:
        time.sleep(2)
        status['running'] = False

# ブログ投稿
@app.route('/api/post-blog', methods=['POST'])
def post_blog():
    if status['running']:
        return jsonify({'ok': False, 'message': '現在処理中です'})
    config = load_config()
    data = request.json or {}
    t = threading.Thread(target=_post_blog_thread, args=(config, data))
    t.start()
    return jsonify({'ok': True, 'message': 'ブログ投稿を開始しました'})

def _post_blog_thread(config, data):
    status.update({'running': True, 'progress': 0, 'message': 'サロンボードにログイン中…', 'phase': 'post'})
    try:
        from bot import SalonBot
        bot = SalonBot(config)
        if not bot.login():
            status.update({'message': 'ログイン失敗', 'running': False})
            return
        status.update({'message': 'ブログを投稿中…', 'progress': 50})
        ok = bot.post_blog(data)
        bot.stop()
        status.update({
            'message': '✅ ブログを投稿しました！' if ok else '❌ 投稿失敗',
            'progress': 100
        })
    except Exception as e:
        status.update({'message': f'エラー: {str(e)}'})
    finally:
        time.sleep(2)
        status['running'] = False

# 一括投稿
@app.route('/api/run-all', methods=['POST'])
def run_all():
    if status['running']:
        return jsonify({'ok': False, 'message': '現在処理中です'})
    config = load_config()
    data = request.json or {}
    t = threading.Thread(target=_run_all_thread, args=(config, data))
    t.start()
    return jsonify({'ok': True, 'message': '一括投稿を開始しました'})

def _run_all_thread(config, data):
    items = data.get('items', [])
    status.update({'running': True, 'progress': 0, 'message': 'サロンボードにログイン中…', 'phase': 'post'})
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
            status.update({
                'message': f'投稿中 ({i+1}/{total})：{label}',
                'progress': int((i+1)/total*100)
            })
            if item.get('type') == 'blog':
                ok = bot.post_blog(item)
            else:
                ok = bot.post_style(item)
            if ok:
                success += 1
            interval = config.get('interval_sec', 5)
            if i < total - 1:
                time.sleep(interval)

        bot.stop()
        status.update({
            'message': f'✅ 完了！{success}/{total}件投稿しました',
            'progress': 100
        })
    except Exception as e:
        status.update({'message': f'エラー: {str(e)}'})
        log.error(f'一括投稿エラー: {e}')
    finally:
        time.sleep(3)
        status['running'] = False

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    log.info(f'🚀 起動 → http://localhost:{port}')
    app.run(host='0.0.0.0', port=port, debug=False)
