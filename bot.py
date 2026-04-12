import time, logging
from pathlib import Path
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

log = logging.getLogger(__name__)

LOGIN_URL  = 'https://salonboard.com/login/'
STYLE_ADD  = 'https://salonboard.com/KNB/draft/styleAdd/'
BLOG_ADD   = 'https://salonboard.com/KNB/draft/blogInput/'
STYLE_LIST = 'https://salonboard.com/KNB/draft/styleList/'
BLOG_LIST  = 'https://salonboard.com/KNB/draft/blogList/'

class SalonBot:
    def __init__(self, config: dict):
        self.config = config
        self.pw = sync_playwright().start()
        self.browser = self.pw.chromium.launch(
            headless=config.get('headless', True),
            slow_mo=500,
            args=['--no-sandbox', '--disable-dev-shm-usage']
        )
        ctx = self.browser.new_context(
            viewport={'width': 1280, 'height': 900},
            locale='ja-JP'
        )
        self.page = ctx.new_page()
        log.info('ブラウザ起動')

    def stop(self):
        try:
            self.browser.close()
            self.pw.stop()
        except:
            pass

    # ログイン
    def login(self) -> bool:
        log.info(f'ログイン中: {self.config.get("email", "")}')
        try:
            self.page.goto(LOGIN_URL, timeout=70000)
            self.page.wait_for_load_state('networkidle', timeout=60000)

            self.page.fill('input[name="inputId"]', self.config.get('email', ''))
            time.sleep(0.3)
            self.page.fill('input[name="inputPass"]', self.config.get('password', ''))
            time.sleep(0.3)
            self.page.click('input[type="submit"], button[type="submit"]')
            self.page.wait_for_load_state('networkidle', timeout=15000)

            if 'login' in self.page.url.lower():
                log.error('ログイン失敗')
                return False

            log.info('✅ ログイン成功')
            return True
        except Exception as e:
            log.error(f'ログインエラー: {e}')
            return False

    # スタイリスト一覧抽出
    def extract_stylists(self) -> list:
        log.info('スタイリスト一覧を取得中…')
        stylists = []
        try:
            self.page.goto(STYLE_ADD, timeout=30000)
            self.page.wait_for_load_state('networkidle')
            time.sleep(1)

            for sel in ['select[name="stylistId"]', 'select[name="staffId"]']:
                options = self.page.query_selector_all(f'{sel} option')
                if options:
                    for opt in options:
                        val = opt.get_attribute('value') or ''
                        text = opt.inner_text().strip()
                        if val and text and val != '0' and '選択' not in text:
                            if not any(s['sb_name'] == text for s in stylists):
                                stylists.append({
                                    'sb_id': val,
                                    'sb_name': text,
                                    'name': text.split('[')[0].strip() if '[' in text else text,
                                })
                    if stylists:
                        break

            log.info(f'✅ スタイリスト {len(stylists)}名 取得')
        except Exception as e:
            log.error(f'スタイリスト取得エラー: {e}')
        return stylists

    # スタイル一覧抽出
    def extract_styles(self, max_pages=3) -> list:
        log.info('スタイル一覧を取得中…')
        styles = []
        try:
            self.page.goto(STYLE_LIST, timeout=30000)
            self.page.wait_for_load_state('networkidle')
            time.sleep(1)

            rows = self.page.query_selector_all('table tr')
            for row in rows[1:]:
                try:
                    cells = row.query_selector_all('td')
                    if len(cells) < 3:
                        continue
                    img_el  = row.query_selector('img')
                    name_el = cells[2] if len(cells) > 2 else None
                    staff_el = cells[3] if len(cells) > 3 else None
                    styles.append({
                        'img_url': img_el.get_attribute('src') if img_el else '',
                        'name': name_el.inner_text().strip() if name_el else '',
                        'staff': staff_el.inner_text().strip() if staff_el else '',
                    })
                except:
                    continue

            log.info(f'✅ スタイル {len(styles)}件 取得')
        except Exception as e:
            log.error(f'スタイル取得エラー: {e}')
        return styles

    # ブログ一覧抽出
    def extract_blogs(self) -> list:
        log.info('ブログ一覧を取得中…')
        blogs = []
        try:
            self.page.goto(BLOG_LIST, timeout=30000)
            self.page.wait_for_load_state('networkidle')
            time.sleep(1)

            rows = self.page.query_selector_all('table tr')
            for row in rows[1:]:
                try:
                    title_el = row.query_selector('a')
                    staff_el = row.query_selector('td:nth-child(3)')
                    title = title_el.inner_text().strip() if title_el else ''
                    staff = staff_el.inner_text().strip() if staff_el else ''
                    if title:
                        blogs.append({'title': title, 'stylist': staff})
                except:
                    continue

            log.info(f'✅ ブログ {len(blogs)}件 取得')
        except Exception as e:
            log.error(f'ブログ取得エラー: {e}')
        return blogs

    # スタイル投稿
    def post_style(self, data: dict) -> bool:
        log.info(f'スタイル投稿: {data.get("style_name", "")}')
        try:
            self.page.goto(STYLE_ADD, timeout=30000)
            self.page.wait_for_load_state('networkidle')

            # スタイリスト選択
            if data.get('stylist'):
                try:
                    self.page.select_option('select[name="stylistId"]', label=data['stylist'])
                except:
                    pass

            # コメント
            if data.get('comment'):
                el = self.page.query_selector('textarea[name="comment"]')
                if el:
                    el.fill(data['comment'][:120])

            # スタイル名
            if data.get('style_name'):
                el = self.page.query_selector('input[name="styleName"]')
                if el:
                    el.fill(data['style_name'][:30])

            # カテゴリ
            cat = '1' if 'ladies' in data.get('category', '') or 'レディース' in data.get('category', '') else '2'
            try:
                self.page.click(f'input[name="sex"][value="{cat}"]')
            except:
                pass

            # 長さ
            if data.get('length'):
                try:
                    self.page.select_option('select[name="length"]', label=data['length'])
                except:
                    pass

            # メニュー
            if data.get('menu'):
                el = self.page.query_selector('textarea[name="menuContent"]')
                if el:
                    el.fill(data['menu'][:50])

            time.sleep(1)

            # 登録ボタン
            btn = self.page.query_selector('input[value="登録"], button:has-text("登録")')
            if btn:
                btn.click()
                self.page.wait_for_load_state('networkidle', timeout=20000)
                log.info(f'✅ スタイル投稿完了')
                return True

            return False
        except Exception as e:
            log.error(f'スタイル投稿エラー: {e}')
            return False

    # ブログ投稿
    def post_blog(self, data: dict) -> bool:
        log.info(f'ブログ投稿: {data.get("title", "")}')
        try:
            self.page.goto(BLOG_ADD, timeout=30000)
            self.page.wait_for_load_state('networkidle')

            # 投稿者
            if data.get('stylist'):
                try:
                    self.page.select_option('select[name="writerId"]', label=data['stylist'])
                except:
                    pass

            # カテゴリ
            cat_map = {'おすすめスタイル': '1', 'プライベート': '2', 'サロンのNEWS': '3'}
            try:
                self.page.select_option('select[name="category"]', value=cat_map.get(data.get('category', 'おすすめスタイル'), '1'))
            except:
                pass

            # タイトル
            el = self.page.query_selector('input[name="title"]')
            if el:
                el.fill(data.get('title', '')[:25])

            # 本文
            el = self.page.query_selector('textarea[name="body"], textarea[name="content"]')
            if el:
                el.fill(data.get('body', '')[:1000])

            time.sleep(1)

            # 確認→登録
            btn = self.page.query_selector('input[value="確認する"], button:has-text("確認する")')
            if btn:
                btn.click()
                self.page.wait_for_load_state('networkidle', timeout=15000)
                time.sleep(1)

            btn = self.page.query_selector('input[value="登録"], button:has-text("登録")')
            if btn:
                btn.click()
                self.page.wait_for_load_state('networkidle', timeout=20000)
                log.info(f'✅ ブログ投稿完了')
                return True

            return False
        except Exception as e:
            log.error(f'ブログ投稿エラー: {e}')
            return False
