"""
AIコメント太郎 - GUI管理アプリ v4.10
tkinterを使ったデスクトップGUIアプリです。
このファイルを実行するとGUIが起動します: python gui_app.py

v4.10（Phase 2: 二レーン化）:
- 発言の振り分け・文脈メモ・切れ目検知・ちょっかい判定を lane_manager.py に分離
- クールダウン中の発言廃棄（実戦で32%）を解消
- 呼びかけ・視聴者コマンドは優先送信で数秒応答に
"""

import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox
import threading
import queue
import logging
import usage_meter  # v4.62: 料金の概算
import sys
import os
import time

# ログをGUIに転送するハンドラー
# v4.63: 相槌用モデルの選択肢（管理画面）
LITE_MODEL_CHOICES = ["gemini-3.5-flash-lite", "gemini-2.5-flash-lite"]

LOG_KEEP_DAYS = 30  # v4.59: 記録ファイルを何日分残すか


def make_file_log_handler(base_dir: str = ""):
    """v4.59: 画面に出る記録を logs/taro_YYYY-MM-DD.log にも書き出す（配信後に原因を調べるため）。
    視聴者の名前やコメントを含むので gitignore（*.log）対象。古いものは LOG_KEEP_DAYS 日分だけ残す"""
    import datetime
    import glob
    base_dir = base_dir or os.path.dirname(os.path.abspath(__file__))
    log_dir = os.path.join(base_dir, "logs")
    os.makedirs(log_dir, exist_ok=True)
    cutoff = time.time() - LOG_KEEP_DAYS * 86400
    for f in glob.glob(os.path.join(log_dir, "taro_*.log")):
        try:
            if os.path.getmtime(f) < cutoff:
                os.remove(f)
        except OSError:
            pass
    path = os.path.join(log_dir, f"taro_{datetime.date.today().isoformat()}.log")
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
    handler._taro_file_log = True
    return handler


def pick_event_kind(now: float, last_nazokake_time: float, nazokake_interval_minutes: float,
                    haiku_enabled: bool = True) -> str:
    """v4.59: 次のイベントを俳句にするか謎かけにするか。
    謎かけは前回（起動時を含む）から nazokake_interval_minutes 分たっていたら1回、それ以外は俳句。
    0以下なら謎かけはしない（配信者の指示「謎かけは2時間に1回くらいでいい」2026-10-08）"""
    if nazokake_interval_minutes and nazokake_interval_minutes > 0             and now - last_nazokake_time >= nazokake_interval_minutes * 60:
        return "nazokake"
    # v4.61: 俳句をやめた日は何もしない（配信者の指示「俳句はもう詠まなくていい」2026-10-30）
    return "haiku" if haiku_enabled else "none"


class _StderrToLog:
    """v4.59: 画面だけで動かすとき（pythonw）は sys.stderr が無く、ライブラリが直接出すエラー表示
    （twitchio の内部エラー等）がどこにも残らなかった。記録（logger）へ流す"""

    def __init__(self, name="stderr"):
        self._log = logging.getLogger(name)
        self._buf = ""

    def write(self, text):
        self._buf += str(text)
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            if line.strip():
                self._log.error(line.rstrip())
        return len(text)

    def flush(self):
        if self._buf.strip():
            self._log.error(self._buf.rstrip())
        self._buf = ""


def install_error_capture():
    """v4.59: 拾われずに消えていたエラーを記録ファイルに残す（2026-10-02 のTwitch切断の原因が追えなかったため）。
    ①裏の手（スレッド）で起きた想定外のエラー ②画面の手で起きた想定外のエラー ③sys.stderr への出力"""
    import sys
    import traceback

    def _thread_hook(args):
        if args.exc_type is SystemExit:
            return
        name = args.thread.name if args.thread else "?"
        logging.getLogger("error_capture").error(
            f"裏の処理（{name}）で想定外のエラー:\n"
            + "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)).rstrip())

    def _main_hook(exc_type, exc_value, exc_tb):
        logging.getLogger("error_capture").error(
            "想定外のエラー:\n" + "".join(traceback.format_exception(exc_type, exc_value, exc_tb)).rstrip())

    threading.excepthook = _thread_hook
    sys.excepthook = _main_hook

    # ライブラリの「お知らせ」（FutureWarning 等。例: google.generativeai のサポート終了）は故障ではない。
    # stderr 経由だと1行ずつ ERROR と出て故障に見えた（2026-10-06）ので、WARNING の1件として記録する
    import warnings

    def _show_warning(message, category, filename, lineno, file=None, line=None):
        text = " ".join(str(message).split())
        logging.getLogger("library_notice").warning(
            f"ライブラリからのお知らせ（故障ではありません）: {category.__name__}: {text}"
            f" [{os.path.basename(filename)}:{lineno}]")

    warnings.showwarning = _show_warning
    if sys.stderr is None or not getattr(sys.stderr, "isatty", lambda: False)():
        sys.stderr = _StderrToLog()


class QueueHandler(logging.Handler):
    def __init__(self, log_queue):
        super().__init__()
        self.log_queue = log_queue

    def emit(self, record):
        self.log_queue.put(self.format(record))


class BotGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("AIコメント太郎 v4.67")
        self.root.geometry("820x660")
        self.root.resizable(True, True)
        self.root.configure(bg="#1a1a2e")

        # カラーテーマ
        self.colors = {
            "bg": "#1a1a2e",
            "panel": "#16213e",
            "accent": "#9147ff",  # Twitchパープル
            "accent_hover": "#772ce8",
            "success": "#00b894",
            "danger": "#d63031",
            "text": "#efeff1",
            "text_dim": "#adadb8",
            "border": "#2d2d4e",
            "log_bg": "#0e0e1a",
            "gemini": "#4285f4",  # Googleブルー
        }

        self.bot_thread = None
        self.bot_running = False
        self.log_queue = queue.Queue()
        self.bot_instance = None

        self._setup_styles()
        self._build_ui()
        self._start_log_polling()

    def _setup_styles(self):
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TFrame", background=self.colors["bg"])
        style.configure("Panel.TFrame", background=self.colors["panel"])
        style.configure("TLabel",
                        background=self.colors["panel"],
                        foreground=self.colors["text"],
                        font=("Yu Gothic UI", 10))
        style.configure("Title.TLabel",
                        background=self.colors["bg"],
                        foreground=self.colors["text"],
                        font=("Yu Gothic UI", 14, "bold"))
        style.configure("Status.TLabel",
                        background=self.colors["panel"],
                        foreground=self.colors["text_dim"],
                        font=("Yu Gothic UI", 9))
        style.configure("TEntry",
                        fieldbackground=self.colors["log_bg"],
                        foreground=self.colors["text"],
                        insertcolor=self.colors["text"],
                        font=("Yu Gothic UI", 10))
        style.configure("TNotebook",
                        background=self.colors["bg"],
                        borderwidth=0)
        style.configure("TNotebook.Tab",
                        background=self.colors["panel"],
                        foreground=self.colors["text_dim"],
                        padding=[12, 6],
                        font=("Yu Gothic UI", 10))
        style.map("TNotebook.Tab",
                  background=[("selected", self.colors["accent"])],
                  foreground=[("selected", self.colors["text"])])

    def _load_game_titles(self) -> list:
        """games/フォルダのJSONからゲームタイトル一覧を読み込む"""
        import json
        import os

        titles = ["なし（自動判断）"]
        base_dir = os.path.dirname(os.path.abspath(__file__))
        games_dir = os.path.join(base_dir, 'games')

        if not os.path.exists(games_dir):
            return titles

        for filename in sorted(os.listdir(games_dir)):
            if not filename.endswith('.json'):
                continue
            filepath = os.path.join(games_dir, filename)
            try:
                with open(filepath, encoding='utf-8') as f:
                    data = json.load(f)
                title = data.get('title')
                if title and title not in titles:
                    titles.append(title)
            except Exception:
                pass

        return titles

    def _build_ui(self):
        # ヘッダー
        header = tk.Frame(self.root, bg=self.colors["bg"], pady=10)
        header.pack(fill="x", padx=16)

        tk.Label(header, text="🎮  AIコメント太郎  v4.67",
                 bg=self.colors["bg"], fg=self.colors["text"],
                 font=("Yu Gothic UI", 16, "bold")).pack(side="left")

        # バージョンバッジ
        tk.Label(header, text="Gemini API",
                 bg=self.colors["gemini"], fg="white",
                 font=("Yu Gothic UI", 9, "bold"),
                 padx=8, pady=2).pack(side="left", padx=8)

        # ステータスバッジ
        self.status_badge = tk.Label(header, text="● 停止中",
                                     bg=self.colors["bg"],
                                     fg=self.colors["danger"],
                                     font=("Yu Gothic UI", 10, "bold"))
        self.status_badge.pack(side="right", padx=8)

        # タブ
        notebook = ttk.Notebook(self.root)
        notebook.pack(fill="both", expand=True, padx=16, pady=(0, 8))

        # タブ1：コントロール＆ログ
        tab_main = ttk.Frame(notebook, style="TFrame")
        notebook.add(tab_main, text="  コントロール  ")

        # タブ2：設定
        tab_settings = ttk.Frame(notebook, style="TFrame")
        notebook.add(tab_settings, text="  設定  ")

        self._build_main_tab(tab_main)
        self._build_settings_tab(tab_settings)

    def _build_main_tab(self, parent):
        # ボタンエリア
        btn_frame = tk.Frame(parent, bg=self.colors["bg"], pady=10)
        btn_frame.pack(fill="x", padx=8)

        # v4.57: 起動のしかたをボタンで選ぶ（設定画面のチェックではなく、押すボタンで決まる）
        #   太郎＋読み上げ … AIコメント・マイク聞き取り＋コメント読み上げ
        #   読み上げだけ   … Twitch受信と読み上げのみ（太郎は投稿しない）
        #   太郎だけ       … 今までどおり（読み上げはTwitchTalkApp・棒読みちゃんに任せる）
        self.start_btns = {}
        for mode, label in (("hybrid", "▶ 太郎＋読み上げ"),
                            ("read_only", "▶ 読み上げだけ"),
                            ("taro_only", "▶ 太郎だけ")):
            btn = tk.Button(
                btn_frame, text=label,
                bg=self.colors["accent"], fg="white",
                font=("Yu Gothic UI", 10, "bold"),
                relief="flat", bd=0, padx=12, pady=8,
                activebackground=self.colors["accent_hover"],
                activeforeground="white",
                cursor="hand2",
                command=lambda m=mode: self.start_bot(m)
            )
            btn.pack(side="left", padx=(0, 6))
            self.start_btns[mode] = btn

        self.stop_btn = tk.Button(
            btn_frame, text="■  Bot 停止",
            bg=self.colors["border"], fg=self.colors["text_dim"],
            font=("Yu Gothic UI", 11, "bold"),
            relief="flat", bd=0, padx=24, pady=8,
            activebackground=self.colors["danger"],
            activeforeground="white",
            cursor="hand2",
            state="disabled",
            command=self.stop_bot
        )
        self.stop_btn.pack(side="left", padx=(0, 8))

        clear_btn = tk.Button(
            btn_frame, text="🗑  ログ消去",
            bg=self.colors["border"], fg=self.colors["text_dim"],
            font=("Yu Gothic UI", 10),
            relief="flat", bd=0, padx=16, pady=8,
            cursor="hand2",
            command=self.clear_log
        )
        clear_btn.pack(side="left", padx=(0, 8))

        # v4.58: 読み上げテスト（OBSの音量合わせ用。太郎自身が音を出すのでOBSのソースで拾える）
        self.read_test_btn = tk.Button(
            btn_frame, text="🔊 読み上げテスト",
            bg=self.colors["border"], fg=self.colors["text"],
            font=("Yu Gothic UI", 10),
            relief="flat", bd=0, padx=12, pady=8,
            cursor="hand2",
            command=self.run_read_aloud_test
        )
        self.read_test_btn.pack(side="left", padx=(0, 8))

        # v4.59: VCモード（2段目）。太郎を起動中だけ押せる。起動時は必ずオフ
        vc_frame = tk.Frame(parent, bg=self.colors["bg"])
        vc_frame.pack(fill="x", padx=8, pady=(0, 6))
        self.vc_btn = tk.Button(
            vc_frame, text="🎧 VCを聞く",
            bg=self.colors["border"], fg=self.colors["text_dim"],
            font=("Yu Gothic UI", 10),
            relief="flat", bd=0, padx=12, pady=6,
            cursor="hand2", state="disabled",
            command=self.toggle_vc
        )
        self.vc_btn.pack(side="left", padx=(0, 8))
        self.vc_label = tk.Label(
            vc_frame, text="VC: オフ（声でも切替:「太郎、VC聞いて」「太郎、VCはいいよ」）",
            bg=self.colors["bg"], fg=self.colors["text_dim"], font=("Yu Gothic UI", 9))
        self.vc_label.pack(side="left")

        # v4.59: 太郎の声をVCに流すスイッチ（3段目）。起動時は必ずオフ
        vc_talk_frame = tk.Frame(parent, bg=self.colors["bg"])
        vc_talk_frame.pack(fill="x", padx=8, pady=(0, 6))
        self.vc_talk_btn = tk.Button(
            vc_talk_frame, text="🗣 太郎の声をVCに流す",
            bg=self.colors["border"], fg=self.colors["text_dim"],
            font=("Yu Gothic UI", 10),
            relief="flat", bd=0, padx=12, pady=6,
            cursor="hand2", state="disabled",
            command=self.toggle_taro_vc
        )
        self.vc_talk_btn.pack(side="left", padx=(0, 8))
        self.vc_talk_label = tk.Label(
            vc_talk_frame, text=self.VC_TALK_OFF_TEXT,
            bg=self.colors["bg"], fg=self.colors["text_dim"], font=("Yu Gothic UI", 9))
        self.vc_talk_label.pack(side="left")

        # 会話ステート表示
        state_frame = tk.Frame(parent, bg=self.colors["panel"], pady=4)
        state_frame.pack(fill="x", padx=8, pady=(0, 4))

        tk.Label(state_frame, text="会話ステート:",
                 bg=self.colors["panel"], fg=self.colors["text_dim"],
                 font=("Yu Gothic UI", 9)).pack(side="left", padx=(8, 4))

        self.state_label = tk.Label(state_frame, text="待機中",
                                    bg=self.colors["panel"], fg=self.colors["gemini"],
                                    font=("Yu Gothic UI", 9, "bold"))
        self.state_label.pack(side="left")

        self.turns_label = tk.Label(state_frame, text="",
                                    bg=self.colors["panel"], fg=self.colors["text_dim"],
                                    font=("Yu Gothic UI", 9))
        self.turns_label.pack(side="left", padx=(8, 0))

        # APIリクエスト数表示
        tk.Label(state_frame, text="|",
                 bg=self.colors["panel"], fg=self.colors["border"],
                 font=("Yu Gothic UI", 9)).pack(side="left", padx=(12, 4))
        tk.Label(state_frame, text="API/分:",
                 bg=self.colors["panel"], fg=self.colors["text_dim"],
                 font=("Yu Gothic UI", 9)).pack(side="left", padx=(0, 4))
        self.api_count_label = tk.Label(state_frame, text="0 / 15",
                                        bg=self.colors["panel"], fg=self.colors["text"],
                                        font=("Yu Gothic UI", 9, "bold"))
        self.api_count_label.pack(side="left")

        # ログエリア
        log_frame = tk.Frame(parent, bg=self.colors["bg"])
        log_frame.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        tk.Label(log_frame, text="ログ",
                 bg=self.colors["bg"], fg=self.colors["text_dim"],
                 font=("Yu Gothic UI", 9)).pack(anchor="w", pady=(0, 4))

        self.log_text = scrolledtext.ScrolledText(
            log_frame,
            bg=self.colors["log_bg"],
            fg=self.colors["text"],
            font=("Consolas", 9),
            relief="flat",
            bd=0,
            state="disabled",
            wrap="word"
        )
        self.log_text.pack(fill="both", expand=True)

        # ログの色設定
        self.log_text.tag_configure("INFO", foreground="#efeff1")
        self.log_text.tag_configure("ERROR", foreground="#ff6b6b")
        self.log_text.tag_configure("WARNING", foreground="#ffd93d")
        self.log_text.tag_configure("DEBUG", foreground="#6c757d")
        self.log_text.tag_configure("COMMENT", foreground="#9147ff")
        self.log_text.tag_configure("FILTER", foreground="#00b894")

    def _build_settings_tab(self, parent):
        # スクロール可能フレーム
        canvas = tk.Canvas(parent, bg=self.colors["bg"], highlightthickness=0)
        scrollbar = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        scroll_frame = tk.Frame(canvas, bg=self.colors["bg"])

        scroll_frame.bind("<Configure>",
                          lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=scroll_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)

        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        def make_section(title, color=None):
            f = tk.Frame(scroll_frame, bg=self.colors["panel"],
                         relief="flat", bd=0)
            f.pack(fill="x", padx=12, pady=(10, 0))
            label_color = color if color else self.colors["accent"]
            tk.Label(f, text=title,
                     bg=self.colors["panel"], fg=label_color,
                     font=("Yu Gothic UI", 10, "bold")).pack(anchor="w", padx=12, pady=(8, 4))
            return f

        def make_field(parent, label, var, show=""):
            row = tk.Frame(parent, bg=self.colors["panel"])
            row.pack(fill="x", padx=12, pady=3)
            tk.Label(row, text=label, width=26, anchor="w",
                     bg=self.colors["panel"], fg=self.colors["text"],
                     font=("Yu Gothic UI", 10)).pack(side="left")
            e = tk.Entry(row, textvariable=var, show=show,
                         bg=self.colors["log_bg"], fg=self.colors["text"],
                         insertbackground=self.colors["text"],
                         relief="flat", bd=4, font=("Yu Gothic UI", 10))
            e.pack(side="left", fill="x", expand=True)
            return e

        def make_note(parent, text):
            tk.Label(parent, text=text,
                     bg=self.colors["panel"], fg=self.colors["text_dim"],
                     font=("Yu Gothic UI", 8), wraplength=620, justify="left"
                     ).pack(anchor="w", padx=12, pady=(0, 6))

        # 設定変数
        self.var_bot_nick = tk.StringVar()
        self.var_bot_token = tk.StringVar()
        self.var_streamer_token = tk.StringVar()
        self.var_twitch_client_id = tk.StringVar()
        self.var_twitch_client_secret = tk.StringVar()
        self.var_channel = tk.StringVar()
        self.var_gemini_api_key = tk.StringVar()
        self.var_gemini_model = tk.StringVar()
        self.var_gemini_model_smart = tk.StringVar()
        self.var_smart_provider = tk.StringVar()
        self.var_openai_base_url = tk.StringVar()
        self.var_openai_model = tk.StringVar()
        self.var_openai_api_key = tk.StringVar()
        self.var_speech_min_length = tk.StringVar()
        self.var_comment_cooldown = tk.StringVar()
        self.var_silence_comment = tk.StringVar()
        self.var_max_turns = tk.StringVar()
        self.var_topic_cooldown = tk.StringVar()
        self.var_retry_count = tk.StringVar()
        self.var_retry_interval = tk.StringVar()
        self.var_chat_mute_enabled = tk.BooleanVar()
        self.var_viewer_comment_reaction_enabled = tk.BooleanVar()
        self.var_reaction_bot_accounts = tk.StringVar()
        self.var_taro_voice_enabled = tk.BooleanVar()  # v4.57
        self.var_taro_voice_style = tk.StringVar()     # v4.57
        self.var_taro_voice_replace = tk.StringVar()   # v4.58
        self.var_taro_voice_pron = tk.StringVar()      # v4.58
        self.var_read_max_chars = tk.StringVar()       # v4.59
        self.var_taro_voice_rpm = tk.StringVar()       # v4.59
        self.var_taro_vc_device = tk.StringVar()       # v4.59
        self.var_taro_vc_volume = tk.StringVar()       # v4.59
        self.var_taro_voice_volume = tk.StringVar()    # v4.64
        self.var_gimmick_enabled = tk.BooleanVar()
        self.var_gimmick_words = tk.StringVar()
        self.var_event_banned_words = tk.StringVar()   # v4.59
        self.var_speech_gimmicks = tk.StringVar()
        self.var_chat_threshold = tk.StringVar()
        self.var_chat_window = tk.StringVar()
        self.var_chat_quiet = tk.StringVar()
        self.var_excluded_accounts = tk.StringVar()
        self.var_ng_words = tk.StringVar()
        self.var_ai_name = tk.StringVar()
        self.var_streamer_name = tk.StringVar()
        self.var_taro_dialect = tk.StringVar()         # v4.60
        self.var_comment_max_tokens = tk.StringVar()
        self.var_viewer_commands_enabled = tk.BooleanVar()
        self.var_viewer_command_prefix = tk.StringVar()
        self.var_command_hello_enabled = tk.BooleanVar()
        self.var_command_status_enabled = tk.BooleanVar()
        self.var_translation_enabled = tk.BooleanVar()        # v4.66
        self.var_translate_japanese = tk.BooleanVar()         # v4.66
        self.var_translation_format = tk.StringVar()          # v4.66
        self.var_translation_skip_phrases = tk.StringVar()    # v4.66

        # Twitch設定
        sec1 = make_section("Twitch 接続設定")
        make_field(sec1, "Botアカウント名", self.var_bot_nick)
        make_field(sec1, "OAuthトークン (Bot)", self.var_bot_token, show="*")
        make_field(sec1, "チャンネル名", self.var_channel)
        make_field(sec1, "OAuthトークン (配信者)", self.var_streamer_token, show="*")
        make_field(sec1, "Client ID", self.var_twitch_client_id, show="*")
        make_field(sec1, "Client Secret", self.var_twitch_client_secret, show="*")
        make_note(sec1, "Client ID・Client SecretはTwitch配信情報の自動取得に使用。dev.twitch.tvのアプリ管理画面から取得。")

        # Gemini API設定（最重要）
        sec_gemini = make_section("Gemini API 設定（最重要）", color=self.colors["gemini"])
        make_field(sec_gemini, "Gemini APIキー", self.var_gemini_api_key, show="*")
        make_note(sec_gemini, "APIキーの取得: https://aistudio.google.com/app/apikey  無料枠: モデルごとに1日約1500リクエスト / 1分15リクエスト")
        # v4.63: 相槌用（ふだんのコメントを書く）モデルを選べるように
        lite_row = tk.Frame(sec_gemini, bg=self.colors["panel"])
        lite_row.pack(fill="x", padx=12, pady=3)
        tk.Label(lite_row, text="相槌用モデル（ふだんのコメント）", width=26, anchor="w",
                 bg=self.colors["panel"], fg=self.colors["text"],
                 font=("Yu Gothic UI", 10)).pack(side="left")
        ttk.Combobox(
            lite_row, textvariable=self.var_gemini_model,
            values=LITE_MODEL_CHOICES, state="readonly",
            font=("Yu Gothic UI", 10), width=24
        ).pack(side="left")
        make_note(sec_gemini, "gemini-3.5-flash-lite: 方言が上手・少し高い（1回 約0.1円）。"
                              "gemini-2.5-flash-lite: 安い（約3分の1）・方言は苦手。保存して次の起動から効きます。"
                              "太郎の声（読み上げ）はこの設定と関係なく、別の声用モデルのままです")
        smart_row = tk.Frame(sec_gemini, bg=self.colors["panel"])
        smart_row.pack(fill="x", padx=12, pady=3)
        tk.Label(smart_row, text="会話用モデル", width=26, anchor="w",
                 bg=self.colors["panel"], fg=self.colors["text"],
                 font=("Yu Gothic UI", 10)).pack(side="left")
        smart_combo = ttk.Combobox(
            smart_row, textvariable=self.var_gemini_model_smart,
            values=["gemini-2.5-flash", "gemini-2.5-flash-lite",
                    "gemini-3.1-flash-lite", "gemini-3.5-flash", "gemini-3.1-pro"],
            font=("Yu Gothic UI", 10), width=24
        )
        smart_combo.pack(side="left")
        make_note(sec_gemini, "呼びかけ・会話モード・視聴者対応・俳句で使う賢いモデル。推奨: gemini-2.5-flash。"
                              "gemini-3.5-flash / gemini-3.1-pro はより高性能（利用料は高め・課金設定必須）。"
                              "生成に失敗したときだけ自動で相槌用モデルが代打で答えます（コスト切替ではなく、応答が途切れないための保険です）。")

        # 外部AI設定（v4.40・上位オプション）
        sec_ext = make_section("外部AI設定（上級者向け・任意）", color="#ff9f43")
        provider_row = tk.Frame(sec_ext, bg=self.colors["panel"])
        provider_row.pack(fill="x", padx=12, pady=3)
        tk.Label(provider_row, text="会話AIの接続先", width=26, anchor="w",
                 bg=self.colors["panel"], fg=self.colors["text"],
                 font=("Yu Gothic UI", 10)).pack(side="left")
        provider_combo = ttk.Combobox(
            provider_row, textvariable=self.var_smart_provider,
            values=["gemini", "openai"],
            state="readonly", font=("Yu Gothic UI", 10), width=12
        )
        provider_combo.pack(side="left")
        make_note(sec_ext, "gemini: 標準（無料枠）/ openai: OpenAI互換の外部AI（OpenAI・OpenRouter・ローカルLLM等）に会話を任せる")
        make_field(sec_ext, "接続先URL", self.var_openai_base_url)
        make_note(sec_ext, "例: https://api.openai.com/v1（OpenAI） / https://openrouter.ai/api/v1（OpenRouter） / http://localhost:11434/v1（Ollama）")
        make_field(sec_ext, "モデル名", self.var_openai_model)
        make_note(sec_ext, "例: gpt-4o-mini / anthropic/claude-sonnet-4.5（OpenRouter経由） / llama3（Ollama）")
        make_field(sec_ext, "外部AIのAPIキー", self.var_openai_api_key, show="*")
        make_note(sec_ext, "外部AIの利用料は自分のアカウント負担になります。接続に失敗した場合は自動でGeminiに戻るので配信は止まりません。")

        # AI キャラクター設定
        sec_ai = make_section("AI キャラクター設定", color="#00b894")
        make_field(sec_ai, "AIの名前", self.var_ai_name)
        make_note(sec_ai, "配信者がこの名前で呼びかけると直接会話モードになります。例: 太郎、アリス")
        make_field(sec_ai, "配信者の名前", self.var_streamer_name)
        make_field(sec_ai, "太郎のしゃべり方（方言）", self.var_taro_dialect)
        make_note(sec_ai, "方言でしゃべらせたい日だけ入れる。例: 名古屋弁、関西弁、博多弁。空欄でいつもの話し方。次の起動から効きます")
        make_note(sec_ai, "AIが配信者を呼ぶときに使用します。例: 配信者名・ニックネームなど")

        tokens_row = tk.Frame(sec_ai, bg=self.colors["panel"])
        tokens_row.pack(fill="x", padx=12, pady=3)
        tk.Label(tokens_row, text="コメント最大長", width=26, anchor="w",
                 bg=self.colors["panel"], fg=self.colors["text"],
                 font=("Yu Gothic UI", 10)).pack(side="left")
        tokens_combo = ttk.Combobox(
            tokens_row, textvariable=self.var_comment_max_tokens,
            values=["150", "300", "500"],
            state="readonly", font=("Yu Gothic UI", 10), width=10
        )
        tokens_combo.pack(side="left")
        make_note(sec_ai, "150: 短め（1文）/ 300: 中文（2〜3文・推奨）/ 500: 長め（3〜5文）")

        # 発言フィルター設定
        sec_filter = make_section("発言フィルター設定")
        make_field(sec_filter, "最小文字数", self.var_speech_min_length)
        make_note(sec_filter, "この文字数以下の発言は無視します。VC向けの短い指示語（「右」「左」等）を除外するため。推奨: 10文字")

        # 会話ステート管理設定
        sec_conv = make_section("会話ステート管理設定")
        make_field(sec_conv, "最大往復回数", self.var_max_turns)
        make_note(sec_conv, "同じ話題を何往復で締めるか。推奨: 3回（3往復したら自動的に話題を締める）")
        make_field(sec_conv, "話題終了後の待機 (秒)", self.var_topic_cooldown)
        make_note(sec_conv, "話題を締めた後、次の話題を振るまで待つ時間。推奨: 60秒")

        # タイミング設定
        sec3 = make_section("タイミング設定")
        make_field(sec3, "コメント間隔 (秒)", self.var_comment_cooldown)
        make_note(sec3, "コメントを投稿する最小間隔（秒）。短すぎると連投になります。推奨: 20秒以上")
        make_field(sec3, "無言検知 (秒)", self.var_silence_comment)
        make_note(sec3, "この秒数以上無言が続いたら話しかけます。推奨: 120秒（2分）以上")
        make_field(sec3, "リトライ回数", self.var_retry_count)
        make_note(sec3, "コメント生成失敗時の再試行回数。レート制限が頻発する場合は 0 を推奨（失敗したら即座にスキップ）")
        make_field(sec3, "リトライ間隔 (秒)", self.var_retry_interval)
        make_note(sec3, "リトライまで待機する秒数。レート制限時は少し待つことで次のリクエストが通りやすくなります。推奨: 5秒以上")

        # チャット監視設定
        sec4 = make_section("他視聴者コメント監視設定")
        chk_row = tk.Frame(sec4, bg=self.colors["panel"])
        chk_row.pack(fill="x", padx=12, pady=3)
        tk.Checkbutton(
            chk_row, text="他の視聴者がコメントしているときはbotを黙らせる",
            variable=self.var_chat_mute_enabled,
            bg=self.colors["panel"], fg=self.colors["text"],
            selectcolor=self.colors["log_bg"],
            activebackground=self.colors["panel"],
            font=("Yu Gothic UI", 10)
        ).pack(side="left")
        make_field(sec4, "活発判定の件数", self.var_chat_threshold)
        make_note(sec4, "直近の時間内にこの件数以上のコメントがあればbotが黙る。推奨: 3")
        make_field(sec4, "活発判定の時間幅 (秒)", self.var_chat_window)
        make_note(sec4, "直近何秒以内のコメントを数えるか。推奨: 60秒")
        make_field(sec4, "静まり判定の秒数", self.var_chat_quiet)
        make_note(sec4, "この秒数間コメントがなければbotが再開する。推奨: 30秒")
        make_field(sec4, "除外アカウント", self.var_excluded_accounts)
        make_note(sec4, "無視するアカウントをカンマ区切りで入力。例: moobot,fossabot")

        # 視聴者コメント反応設定
        chk_reaction_row = tk.Frame(sec4, bg=self.colors["panel"])
        chk_reaction_row.pack(fill="x", padx=12, pady=3)
        tk.Checkbutton(
            chk_reaction_row, text="他の視聴者コメント・ボット通知に反応する",
            variable=self.var_viewer_comment_reaction_enabled,
            bg=self.colors["panel"], fg=self.colors["text"],
            selectcolor=self.colors["log_bg"],
            activebackground=self.colors["panel"],
            font=("Yu Gothic UI", 10)
        ).pack(side="left")
        make_field(sec4, "反応するボットアカウント", self.var_reaction_bot_accounts)
        make_note(sec4, "お知らせ系ボットのみ指定。例: nightbot,streamelements")

        # 読み上げ設定（v4.57）。太郎を動かすか・読み上げるかは、画面上部の起動ボタンで選ぶ
        make_note(sec4, "読み上げは画面上部の「▶ 太郎＋読み上げ」「▶ 読み上げだけ」で動きます（日本語=VOICEVOX / 英語・中国語=Gemini）")
        make_note(sec4, "そのときは TwitchTalkApp・棒読みちゃんを起動しない（二重に読まれます）")
        make_note(sec4, "配信に乗せるには、OBSに太郎（pythonw.exe）のアプリケーション音声キャプチャが必要です")
        make_field(sec4, "読み上げの最大文字数", self.var_read_max_chars)
        make_note(sec4, "日本語のコメントをこの文字数で切って「以下略」にします（0で切らない）")

        chk_taro_voice_row = tk.Frame(sec4, bg=self.colors["panel"])
        chk_taro_voice_row.pack(fill="x", padx=12, pady=3)
        tk.Checkbutton(
            chk_taro_voice_row, text="太郎の発言をGeminiの声で読む（オフならVOICEVOX）",
            variable=self.var_taro_voice_enabled,
            bg=self.colors["panel"], fg=self.colors["text"],
            selectcolor=self.colors["log_bg"],
            activebackground=self.colors["panel"],
            font=("Yu Gothic UI", 10)
        ).pack(side="left")
        make_note(sec4, "「▶ 太郎＋読み上げ」で起動したときだけ働きます。費用の目安: 1配信200回で約40円")
        make_field(sec4, "太郎の声の口調", self.var_taro_voice_style)
        make_note(sec4, "Geminiへの話し方の指示（声には出ません）。例: 親しい友達にツッコむような、ちょっと生意気な口調で")
        make_field(sec4, "太郎の声の読み替え", self.var_taro_voice_replace)
        make_note(sec4, "声にするときだけ置き換える語（チャットの文は変わらない）。「元=読み」をカンマ区切り。例: ひげさん=ヒゲさん")
        make_field(sec4, "太郎の声 1分あたりの回数", self.var_taro_voice_rpm)
        make_note(sec4, "これを超えそうなときは予備のモデルの声で作ります（0で数えない。上位版を使うときは上限1分10回なので8）")
        make_field(sec4, "太郎の声の大きさ (%)", self.var_taro_voice_volume)
        make_note(sec4, "視聴者コメントの読み上げと同じ大きさを100として、太郎の声だけ変えます（配信にもモニターにも効きます）。次の起動から")
        make_field(sec4, "太郎の声をVCに流す出力先", self.var_taro_vc_device)
        make_note(sec4, "VCモード中だけ、太郎の発言をこの出力先にも鳴らします（空欄なら流さない）。Wave LinkでVC用のミックスに入れておく")
        make_field(sec4, "VCに流す太郎の声の大きさ (%)", self.var_taro_vc_volume)
        make_note(sec4, "配信の太郎の声を100として。VCで大きすぎたら下げる（おじさんのマイクの音量は変わりません）")
        make_field(sec4, "太郎の声の読み方", self.var_taro_voice_pron)
        make_note(sec4, "抑揚の指示（声には出ません）。例: 「ヒゲさん」は「ヒ」を低く、「ゲさん」を高く平らに読む")

        # ギミック参加設定（v4.53）
        chk_gimmick_row = tk.Frame(sec4, bg=self.colors["panel"])
        chk_gimmick_row.pack(fill="x", padx=12, pady=3)
        tk.Checkbutton(
            chk_gimmick_row, text="ボット告知のギミックに参加する（単語だけ投稿）",
            variable=self.var_gimmick_enabled,
            bg=self.colors["panel"], fg=self.colors["text"],
            selectcolor=self.colors["log_bg"],
            activebackground=self.colors["panel"],
            font=("Yu Gothic UI", 10)
        ).pack(side="left")
        make_field(sec4, "参加するギミック単語", self.var_gimmick_words)
        make_field(sec4, "俳句・謎かけで使わない言葉", self.var_event_banned_words)
        make_note(sec4, "カンマ区切り。例: 夜霧,月明かり")
        make_note(sec4, "告知にこの単語があると太郎がその単語だけを投稿。例: 行進,ランダム,おなかすいた")
        make_field(sec4, "音声トリガーのギミック", self.var_speech_gimmicks)
        make_note(sec4, "配信者の発言に反応して単語を投稿。書式: 聞いた語=投稿する語。例: ビクロイ=gg")

        # チャット翻訳（v4.66）。読み上げ・太郎AIの起動状態には連動しない
        sec_translation = make_section("チャット翻訳", color="#54a0ff")
        translation_row = tk.Frame(sec_translation, bg=self.colors["panel"])
        translation_row.pack(fill="x", padx=12, pady=3)
        tk.Checkbutton(
            translation_row, text="翻訳（英語など→日本語）",
            variable=self.var_translation_enabled,
            bg=self.colors["panel"], fg=self.colors["text"],
            selectcolor=self.colors["log_bg"],
            activebackground=self.colors["panel"],
            font=("Yu Gothic UI", 10)
        ).pack(side="left")
        japanese_row = tk.Frame(sec_translation, bg=self.colors["panel"])
        japanese_row.pack(fill="x", padx=12, pady=3)
        tk.Checkbutton(
            japanese_row, text="日本語も英訳する",
            variable=self.var_translate_japanese,
            bg=self.colors["panel"], fg=self.colors["text"],
            selectcolor=self.colors["log_bg"],
            activebackground=self.colors["panel"],
            font=("Yu Gothic UI", 10)
        ).pack(side="left")
        make_note(sec_translation, "どの起動ボタンでも、翻訳がオンなら動きます。訳は太郎のアカウントで投稿し、読み上げません")
        make_field(sec_translation, "訳の投稿書式", self.var_translation_format)
        make_note(sec_translation, "使える印: {name}=表示名、{text}=訳文、{language}=元の言語、{language_tag}=英語は空・その他は「・スペイン語」など")
        make_field(sec_translation, "翻訳しない短い言葉", self.var_translation_skip_phrases)
        make_note(sec_translation, "カンマ区切り。例: gg,lol,www,888,草")

        # 視聴者コマンド設定
        sec_cmd = make_section("視聴者コマンド設定", color="#ffd93d")
        chk_cmd_row = tk.Frame(sec_cmd, bg=self.colors["panel"])
        chk_cmd_row.pack(fill="x", padx=12, pady=3)
        tk.Checkbutton(
            chk_cmd_row, text="視聴者コマンドを有効にする",
            variable=self.var_viewer_commands_enabled,
            bg=self.colors["panel"], fg=self.colors["text"],
            selectcolor=self.colors["log_bg"],
            activebackground=self.colors["panel"],
            font=("Yu Gothic UI", 10)
        ).pack(side="left")
        make_field(sec_cmd, "コマンドプレフィックス", self.var_viewer_command_prefix)
        make_note(sec_cmd, "視聴者がAIに質問するコマンド。例: !太郎 と入力すると !太郎 こんにちは で質問できます")
        chk_hello_row = tk.Frame(sec_cmd, bg=self.colors["panel"])
        chk_hello_row.pack(fill="x", padx=12, pady=3)
        tk.Checkbutton(
            chk_hello_row, text="!hello コマンドを有効にする（視聴者が挨拶するとAIが返す）",
            variable=self.var_command_hello_enabled,
            bg=self.colors["panel"], fg=self.colors["text"],
            selectcolor=self.colors["log_bg"],
            activebackground=self.colors["panel"],
            font=("Yu Gothic UI", 10)
        ).pack(side="left")
        chk_status_row = tk.Frame(sec_cmd, bg=self.colors["panel"])
        chk_status_row.pack(fill="x", padx=12, pady=3)
        tk.Checkbutton(
            chk_status_row, text="!status コマンドを有効にする（視聴者が配信状況を聞くとAIが答える）",
            variable=self.var_command_status_enabled,
            bg=self.colors["panel"], fg=self.colors["text"],
            selectcolor=self.colors["log_bg"],
            activebackground=self.colors["panel"],
            font=("Yu Gothic UI", 10)
        ).pack(side="left")

        # 保存ボタン
        btn_row = tk.Frame(scroll_frame, bg=self.colors["bg"])
        btn_row.pack(fill="x", padx=12, pady=16)

        tk.Button(
            btn_row, text="💾  設定を保存",
            bg=self.colors["success"], fg="white",
            font=("Yu Gothic UI", 11, "bold"),
            relief="flat", bd=0, padx=24, pady=8,
            cursor="hand2",
            command=self.save_settings
        ).pack(side="left")

        # 設定を読み込む
        self._load_settings()

    def _load_settings(self):
        """config.pyから設定を読み込む"""
        try:
            import importlib.util
            config_path = os.path.join(os.path.dirname(__file__), "config.py")
            spec = importlib.util.spec_from_file_location("config", config_path)
            cfg = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cfg)

            self.var_bot_nick.set(getattr(cfg, "BOT_NICK", ""))
            self.var_bot_token.set(getattr(cfg, "BOT_TOKEN", ""))
            self.var_streamer_token.set(getattr(cfg, "STREAMER_TOKEN", ""))
            self.var_twitch_client_id.set(getattr(cfg, "TWITCH_CLIENT_ID", ""))
            self.var_twitch_client_secret.set(getattr(cfg, "TWITCH_CLIENT_SECRET", ""))
            self.var_channel.set(getattr(cfg, "CHANNEL_NAME", ""))
            self.var_gemini_api_key.set(getattr(cfg, "GEMINI_API_KEY", ""))
            self.var_gemini_model.set(getattr(cfg, "GEMINI_MODEL", "gemini-2.5-flash-lite"))
            self.var_gemini_model_smart.set(getattr(cfg, "GEMINI_MODEL_SMART", "gemini-2.5-flash"))
            self.var_smart_provider.set(getattr(cfg, "SMART_PROVIDER", "gemini"))
            self.var_openai_base_url.set(getattr(cfg, "OPENAI_BASE_URL", "https://api.openai.com/v1"))
            self.var_openai_model.set(getattr(cfg, "OPENAI_MODEL", "gpt-4o-mini"))
            self.var_openai_api_key.set(getattr(cfg, "OPENAI_API_KEY", ""))
            self.var_speech_min_length.set(str(getattr(cfg, "SPEECH_MIN_LENGTH", "10")))
            self.var_comment_cooldown.set(str(getattr(cfg, "COMMENT_COOLDOWN_SECONDS", "20")))
            self.var_silence_comment.set(str(getattr(cfg, "SILENCE_COMMENT_THRESHOLD", "120")))
            self.var_max_turns.set(str(getattr(cfg, "CONVERSATION_MAX_TURNS", "3")))
            self.var_topic_cooldown.set(str(getattr(cfg, "TOPIC_COOLDOWN_SECONDS", "60")))
            self.var_retry_count.set(str(getattr(cfg, "COMMENT_RETRY_COUNT", "2")))
            self.var_retry_interval.set(str(getattr(cfg, "COMMENT_RETRY_INTERVAL", "5")))
            self.var_chat_mute_enabled.set(getattr(cfg, "CHAT_ACTIVITY_MUTE_ENABLED", True))
            self.var_viewer_comment_reaction_enabled.set(getattr(cfg, "VIEWER_COMMENT_REACTION_ENABLED", True))
            self.var_reaction_bot_accounts.set(getattr(cfg, "REACTION_BOT_ACCOUNTS", "nightbot,streamelements"))
            self.var_taro_voice_enabled.set(getattr(cfg, "TARO_VOICE_ENABLED", False))
            self.var_taro_voice_style.set(getattr(cfg, "TARO_VOICE_STYLE", ""))
            self.var_taro_voice_replace.set(getattr(cfg, "TARO_VOICE_REPLACE", ""))
            self.var_taro_voice_pron.set(getattr(cfg, "TARO_VOICE_PRONUNCIATION", ""))
            self.var_read_max_chars.set(str(getattr(cfg, "READ_ALOUD_MAX_CHARS_JA", 150)))
            self.var_taro_voice_rpm.set(str(getattr(cfg, "TARO_VOICE_MAX_PER_MINUTE", 0)))
            self.var_taro_vc_device.set(getattr(cfg, "TARO_VC_OUTPUT_DEVICE", ""))
            self.var_taro_vc_volume.set(str(getattr(cfg, "TARO_VC_VOLUME", 50)))
            self.var_taro_voice_volume.set(str(getattr(cfg, "TARO_VOICE_VOLUME", 100)))
            self.var_gimmick_enabled.set(getattr(cfg, "GIMMICK_ENABLED", True))
            self.var_gimmick_words.set(getattr(cfg, "GIMMICK_WORDS", "行進,ランダム,おなかすいた"))
            self.var_event_banned_words.set(getattr(cfg, "EVENT_BANNED_WORDS", ""))
            self.var_taro_dialect.set(getattr(cfg, "TARO_DIALECT", ""))
            self.var_speech_gimmicks.set(getattr(cfg, "SPEECH_GIMMICKS", "ビクロイ=gg"))
            self.var_chat_threshold.set(str(getattr(cfg, "CHAT_ACTIVITY_THRESHOLD", "3")))
            self.var_chat_window.set(str(getattr(cfg, "CHAT_ACTIVITY_WINDOW_SECONDS", "60")))
            self.var_chat_quiet.set(str(getattr(cfg, "CHAT_QUIET_RESUME_SECONDS", "30")))
            self.var_excluded_accounts.set(getattr(cfg, "EXCLUDED_ACCOUNTS", "nightbot,streamelements,moobot,fossabot"))
            self.var_ng_words.set(getattr(cfg, "NG_WORDS", ""))
            self.var_ai_name.set(getattr(cfg, "AI_NAME", "AIコメント太郎"))
            self.var_streamer_name.set(getattr(cfg, "STREAMER_NAME", ""))
            self.var_comment_max_tokens.set(str(getattr(cfg, "COMMENT_MAX_TOKENS", "300")))
            self.var_viewer_commands_enabled.set(getattr(cfg, "VIEWER_COMMANDS_ENABLED", True))
            self.var_viewer_command_prefix.set(getattr(cfg, "VIEWER_COMMAND_PREFIX", "!太郎"))
            self.var_command_hello_enabled.set(getattr(cfg, "COMMAND_HELLO_ENABLED", True))
            self.var_command_status_enabled.set(getattr(cfg, "COMMAND_STATUS_ENABLED", True))
            self.var_translation_enabled.set(getattr(cfg, "TRANSLATION_ENABLED", False))
            self.var_translate_japanese.set(getattr(cfg, "TRANSLATE_JAPANESE_TO_ENGLISH", False))
            self.var_translation_format.set(getattr(
                cfg, "TRANSLATION_FORMAT", "[訳{language_tag}] {name}: {text}"))
            self.var_translation_skip_phrases.set(getattr(
                cfg, "TRANSLATION_SKIP_PHRASES", "gg,lol,www,888,草"))
        except Exception as e:
            self._append_log(f"設定の読み込みに失敗しました: {e}", "ERROR")

    def save_settings(self):
        """設定をconfig.pyとtaro_secrets.pyに書き込む"""
        try:
            base_dir = os.path.dirname(__file__)
            config_path = os.path.join(base_dir, "config.py")
            # v4.0: taro_secrets.py優先、なければ旧secrets.py
            secrets_path = os.path.join(base_dir, "taro_secrets.py")
            if not os.path.exists(secrets_path):
                secrets_path = os.path.join(base_dir, "secrets.py")

            with open(config_path, "r", encoding="utf-8") as f:
                content = f.read()

            def replace_value(text, key, new_value, is_string=True):
                import re
                if is_string:
                    pattern = rf'^({key}\s*=\s*)["\'].*?["\']'
                    replacement = rf'\g<1>"{new_value}"'
                else:
                    pattern = rf'^({key}\s*=\s*)[\w.]+$'
                    replacement = rf'\g<1>{new_value}'
                return re.sub(pattern, replacement, text, flags=re.MULTILINE)

            if self.var_gemini_model.get() in LITE_MODEL_CHOICES:  # v4.63
                content = replace_value(content, "GEMINI_MODEL", self.var_gemini_model.get())
            content = replace_value(content, "GEMINI_MODEL_SMART",
                                    self.var_gemini_model_smart.get())
            content = replace_value(content, "SMART_PROVIDER",
                                    self.var_smart_provider.get())
            content = replace_value(content, "OPENAI_BASE_URL",
                                    self.var_openai_base_url.get())
            content = replace_value(content, "OPENAI_MODEL",
                                    self.var_openai_model.get())
            content = replace_value(content, "SPEECH_MIN_LENGTH",
                                    self.var_speech_min_length.get(), is_string=False)
            content = replace_value(content, "COMMENT_COOLDOWN_SECONDS",
                                    self.var_comment_cooldown.get(), is_string=False)
            content = replace_value(content, "SILENCE_COMMENT_THRESHOLD",
                                    self.var_silence_comment.get(), is_string=False)
            content = replace_value(content, "CONVERSATION_MAX_TURNS",
                                    self.var_max_turns.get(), is_string=False)
            content = replace_value(content, "TOPIC_COOLDOWN_SECONDS",
                                    self.var_topic_cooldown.get(), is_string=False)
            content = replace_value(content, "COMMENT_RETRY_COUNT",
                                    self.var_retry_count.get(), is_string=False)
            content = replace_value(content, "COMMENT_RETRY_INTERVAL",
                                    self.var_retry_interval.get(), is_string=False)
            content = replace_value(content, "CHAT_ACTIVITY_MUTE_ENABLED",
                                    str(self.var_chat_mute_enabled.get()), is_string=False)
            content = replace_value(content, "VIEWER_COMMENT_REACTION_ENABLED",
                                    str(self.var_viewer_comment_reaction_enabled.get()), is_string=False)
            content = replace_value(content, "REACTION_BOT_ACCOUNTS",
                                    self.var_reaction_bot_accounts.get())
            content = replace_value(content, "TARO_VOICE_ENABLED",
                                    str(self.var_taro_voice_enabled.get()), is_string=False)
            content = replace_value(content, "TARO_VOICE_STYLE",
                                    self.var_taro_voice_style.get().replace('"', '').replace("'", ""))
            content = replace_value(content, "TARO_VOICE_REPLACE",
                                    self.var_taro_voice_replace.get().replace('"', '').replace("'", ""))
            # 数字以外が入ると config.py が壊れて太郎が起動しなくなるので、数字のときだけ保存
            _max_chars = self.var_read_max_chars.get().strip()
            if _max_chars.isdigit():
                content = replace_value(content, "READ_ALOUD_MAX_CHARS_JA", _max_chars, is_string=False)
            _rpm = self.var_taro_voice_rpm.get().strip()
            if _rpm.isdigit():
                content = replace_value(content, "TARO_VOICE_MAX_PER_MINUTE", _rpm, is_string=False)
            content = replace_value(content, "TARO_VC_OUTPUT_DEVICE",
                                    self.var_taro_vc_device.get().replace('"', '').replace("'", ""))
            _tv_vol = self.var_taro_voice_volume.get().strip()  # v4.64
            if _tv_vol.isdigit():
                content = replace_value(content, "TARO_VOICE_VOLUME", _tv_vol, is_string=False)
            _vc_vol = self.var_taro_vc_volume.get().strip()
            if _vc_vol.isdigit():
                content = replace_value(content, "TARO_VC_VOLUME", _vc_vol, is_string=False)
            content = replace_value(content, "TARO_VOICE_PRONUNCIATION",
                                    self.var_taro_voice_pron.get().replace('"', '').replace("'", ""))
            content = replace_value(content, "GIMMICK_ENABLED",
                                    str(self.var_gimmick_enabled.get()), is_string=False)
            content = replace_value(content, "GIMMICK_WORDS",
                                    self.var_gimmick_words.get())
            content = replace_value(content, "TARO_DIALECT",
                                    self.var_taro_dialect.get().replace('"', '').replace("'", ""))
            content = replace_value(content, "EVENT_BANNED_WORDS",
                                    self.var_event_banned_words.get().replace('"', '').replace("'", ""))
            content = replace_value(content, "SPEECH_GIMMICKS",
                                    self.var_speech_gimmicks.get())
            content = replace_value(content, "CHAT_ACTIVITY_THRESHOLD",
                                    self.var_chat_threshold.get(), is_string=False)
            content = replace_value(content, "CHAT_ACTIVITY_WINDOW_SECONDS",
                                    self.var_chat_window.get(), is_string=False)
            content = replace_value(content, "CHAT_QUIET_RESUME_SECONDS",
                                    self.var_chat_quiet.get(), is_string=False)
            content = replace_value(content, "COMMENT_MAX_TOKENS",
                                    self.var_comment_max_tokens.get(), is_string=False)
            content = replace_value(content, "VIEWER_COMMANDS_ENABLED",
                                    str(self.var_viewer_commands_enabled.get()), is_string=False)
            content = replace_value(content, "COMMAND_HELLO_ENABLED",
                                    str(self.var_command_hello_enabled.get()), is_string=False)
            content = replace_value(content, "COMMAND_STATUS_ENABLED",
                                    str(self.var_command_status_enabled.get()), is_string=False)
            content = replace_value(content, "TRANSLATION_ENABLED",
                                    str(self.var_translation_enabled.get()), is_string=False)
            content = replace_value(content, "TRANSLATE_JAPANESE_TO_ENGLISH",
                                    str(self.var_translate_japanese.get()), is_string=False)
            content = replace_value(
                content, "TRANSLATION_FORMAT",
                self.var_translation_format.get().replace('"', '').replace("'", ""))
            content = replace_value(
                content, "TRANSLATION_SKIP_PHRASES",
                self.var_translation_skip_phrases.get().replace('"', '').replace("'", ""))

            with open(config_path, "w", encoding="utf-8") as f:
                f.write(content)

            # 個人設定はsecrets.pyに保存
            if os.path.exists(secrets_path):
                with open(secrets_path, "r", encoding="utf-8") as f:
                    secrets_content = f.read()

                # キーが存在しない場合は末尾に自動追記
                def ensure_key(content, key, value, is_string=True):
                    if key not in content:
                        if is_string:
                            content += f'\n{key} = "{value}"\n'
                        else:
                            content += f'\n{key} = {value}\n'
                    return content

                secrets_content = ensure_key(secrets_content, "STREAMER_NAME", self.var_streamer_name.get())
                secrets_content = ensure_key(secrets_content, "REACTION_BOT_ACCOUNTS", self.var_reaction_bot_accounts.get())

                secrets_content = replace_value(secrets_content, "BOT_NICK", self.var_bot_nick.get())
                secrets_content = replace_value(secrets_content, "BOT_TOKEN", self.var_bot_token.get())
                secrets_content = ensure_key(secrets_content, "STREAMER_TOKEN", self.var_streamer_token.get())
                secrets_content = replace_value(secrets_content, "STREAMER_TOKEN", self.var_streamer_token.get())
                secrets_content = ensure_key(secrets_content, "TWITCH_CLIENT_ID", self.var_twitch_client_id.get())
                secrets_content = replace_value(secrets_content, "TWITCH_CLIENT_ID", self.var_twitch_client_id.get())
                secrets_content = ensure_key(secrets_content, "TWITCH_CLIENT_SECRET", self.var_twitch_client_secret.get())
                secrets_content = replace_value(secrets_content, "TWITCH_CLIENT_SECRET", self.var_twitch_client_secret.get())
                secrets_content = replace_value(secrets_content, "CHANNEL_NAME", self.var_channel.get())
                secrets_content = replace_value(secrets_content, "GEMINI_API_KEY", self.var_gemini_api_key.get())
                secrets_content = ensure_key(secrets_content, "OPENAI_API_KEY", self.var_openai_api_key.get())
                secrets_content = replace_value(secrets_content, "OPENAI_API_KEY", self.var_openai_api_key.get())
                secrets_content = replace_value(secrets_content, "AI_NAME", self.var_ai_name.get())
                secrets_content = replace_value(secrets_content, "STREAMER_NAME", self.var_streamer_name.get())
                secrets_content = replace_value(secrets_content, "VIEWER_COMMAND_PREFIX", self.var_viewer_command_prefix.get())
                secrets_content = replace_value(secrets_content, "EXCLUDED_ACCOUNTS", self.var_excluded_accounts.get())

                with open(secrets_path, "w", encoding="utf-8") as f:
                    f.write(secrets_content)

            # NGワードはconfig.pyに保存
            content = replace_value(content, "NG_WORDS", self.var_ng_words.get())

            messagebox.showinfo("保存完了", "設定を保存しました。\n変更を反映するにはBotを再起動してください。")
        except Exception as e:
            messagebox.showerror("エラー", f"設定の保存に失敗しました:\n{e}")

    def start_bot(self, mode: str = "hybrid"):
        """Botを別スレッドで起動する。
        v4.57: mode = "hybrid"（太郎＋読み上げ）/ "read_only"（読み上げだけ）/ "taro_only"（太郎だけ）"""
        if self.bot_running:
            return

        self.bot_running = True
        self.run_mode = mode
        for btn in self.start_btns.values():
            btn.config(state="disabled", bg=self.colors["border"], fg=self.colors["text_dim"])
        self.stop_btn.config(state="normal", bg=self.colors["danger"], fg="white")
        self.status_badge.config(text="● 稼働中", fg=self.colors["success"])

        # ロギングをGUIに転送（全ての既存ハンドラーを削除してからQueueHandlerのみ追加）
        root_logger = logging.getLogger()
        for h in root_logger.handlers[:]:
            root_logger.removeHandler(h)
        queue_handler = QueueHandler(self.log_queue)
        queue_handler.setFormatter(logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%H:%M:%S"
        ))
        root_logger.addHandler(queue_handler)
        # v4.59: 記録をファイルにも残す（失敗しても太郎は動かす）
        try:
            root_logger.addHandler(make_file_log_handler())
        except Exception as e:
            self._append_log(f"記録ファイルを作れませんでした（画面の記録は出ます）: {e}", "WARNING")
        install_error_capture()
        root_logger.setLevel(logging.INFO)

        self.bot_thread = threading.Thread(target=self._run_bot, daemon=True)
        self.bot_thread.start()

    def _run_bot(self):
        """Botのメインループを実行する（別スレッド）"""
        try:
            # モジュールを再読み込みして最新の設定を反映
            for mod_name in ["config", "audio_module",
                             "comment_generator", "twitch_module",
                             "lane_manager", "profile_manager", "llm_client", "translator"]:
                if mod_name in sys.modules:
                    del sys.modules[mod_name]

            import config
            from audio_module import AudioModule
            from comment_generator import CommentGenerator, CommentTrigger
            from twitch_module import TwitchModule
            from lane_manager import LaneManager

            # モジュール再インポート後、ルートロガーのハンドラーを再度クリーンアップしてQueueHandlerのみにする
            # （モジュールインポート時に追加ハンドラーが生じる場合の対策）
            _root_logger = logging.getLogger()
            _queue_handlers = [h for h in _root_logger.handlers if isinstance(h, QueueHandler)]
            _file_handlers = [h for h in _root_logger.handlers if getattr(h, "_taro_file_log", False)]
            for h in _root_logger.handlers[:]:
                _root_logger.removeHandler(h)
            for h in _file_handlers[-1:]:  # v4.59: 記録ファイルは残す
                _root_logger.addHandler(h)
            if _queue_handlers:
                _root_logger.addHandler(_queue_handlers[-1])
            else:
                _qh = QueueHandler(self.log_queue)
                _qh.setFormatter(logging.Formatter(
                    "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                    datefmt="%H:%M:%S"
                ))
                _root_logger.addHandler(_qh)
            _root_logger.setLevel(logging.INFO)

            logger = logging.getLogger("gui_bot")

            # v4.57: 押されたボタンで起動のしかたを決める（config.pyの値より優先）
            self._apply_run_mode(config, getattr(self, 'run_mode', 'hybrid'))

            # v4.57: 「読み上げだけ」モード（太郎のAI・マイクを動かさない日）
            if not getattr(config, 'TARO_AI_ENABLED', True):
                self._run_read_only(config, TwitchModule, logger)
                return

            logger.info("=" * 50)
            # 起動のしかたを記録に残す（以前は常に「VCモード」と出ていて、VCを使った日と区別できなかった）
            _mode_name = "太郎＋読み上げ" if getattr(config, 'READ_ALOUD_ENABLED', False) else "太郎だけ"
            logger.info(f"AIコメント太郎 v4.67 を「{_mode_name}」で起動します")
            usage_meter.reset()  # v4.62: 料金の概算はこの起動から数える
            logger.info(f"チャンネル: #{config.CHANNEL_NAME}")
            _engine = getattr(config, 'SPEECH_ENGINE', 'whisper')
            _engine_label = f"faster-whisper {getattr(config, 'WHISPER_MODEL_SIZE', 'medium')}（ローカル）" if _engine == 'whisper' else "Google Web Speech API"
            logger.info(f"音声認識: {_engine_label}")
            if (getattr(config, 'SMART_PROVIDER', 'gemini') or 'gemini').lower() == 'openai':
                logger.info(f"コメント生成: 相槌={config.GEMINI_MODEL} / 会話={getattr(config, 'OPENAI_MODEL', '')}（外部AI・OpenAI互換）")
            else:
                _smart = getattr(config, 'GEMINI_MODEL_SMART', '') or config.GEMINI_MODEL
                logger.info(f"コメント生成: 相槌={config.GEMINI_MODEL} / 会話={_smart}")
            logger.info(f"発言フィルター: {config.SPEECH_MIN_LENGTH}文字以下を無視")
            logger.info(f"会話ステート: 最大{config.CONVERSATION_MAX_TURNS}往復 / {config.TOPIC_COOLDOWN_SECONDS}秒クールダウン")
            logger.info(f"二レーン化: 切れ目{getattr(config, 'CONTEXT_GAP_SECONDS', 7)}秒 / 最低間隔{config.COMMENT_COOLDOWN_SECONDS}秒 / ちょっかい確率{int(getattr(config, 'CHOKKAI_PROBABILITY', 0.25) * 100)}%")
            logger.info("=" * 50)

            comment_gen = CommentGenerator(config)
            twitch = TwitchModule(config)
            audio = AudioModule(config)
            audio.set_config(config)  # NGワード前段階フィルター用

            # v4.20: 手帳の固有名詞辞書をWhisperの認識ヒントに流す
            # v4.43: 訂正辞書（誤変換→正しい語）も耳に適用する
            try:
                if comment_gen._profile_manager:
                    audio.set_extra_vocabulary(comment_gen._profile_manager.get_whisper_terms())
                    audio.set_corrections(comment_gen._profile_manager.get_corrections())
            except Exception:
                pass
            self.bot_instance = {
                "audio": audio,
                "twitch": twitch,
                "comment_gen": comment_gen,
            }

            # ============================================================
            # v4.10: 二レーン化（Phase 2）
            # 発言の振り分け・文脈メモ・切れ目検知・ちょっかい判定は
            # すべて lane_manager.py に分離した。
            # ・即時レーン: 呼びかけ/コマンド/名指し → クールダウン無視・優先送信
            # ・文脈レーン: 独り言を貯めて会話の切れ目で1コメント（廃棄ゼロ）
            # ============================================================
            lanes = LaneManager(
                config, comment_gen, twitch, audio,
                log_queue=self.log_queue,
                state_display=lambda: self._update_state_display(comment_gen),
            )

            # 入力の受け口をレーン管理に接続
            audio.set_speech_callback(lanes.on_speech)
            audio.set_silence_callback(lanes.on_silence)
            twitch.set_viewer_command_callback(lanes.on_viewer_command)
            twitch.set_viewer_comment_callback(lanes.on_viewer_comment)

            # v4.57: 読み上げ（棒読みちゃん・TwitchTalkAppの代わり）。オンのときだけ
            if getattr(config, 'READ_ALOUD_ENABLED', False):
                try:
                    from read_aloud import ReadAloudWorker
                    read_aloud = ReadAloudWorker(config, gemini_api_key=getattr(config, 'GEMINI_API_KEY', ''))
                    read_aloud.start()
                    twitch.set_read_aloud_worker(read_aloud)
                    self.bot_instance["read_aloud"] = read_aloud
                    logger.info("読み上げ: オン（日本語=VOICEVOX / 英語・中国語=Gemini TTS）")
                    if getattr(config, 'TARO_VOICE_ENABLED', False):
                        logger.info(f"太郎の声: Gemini（{getattr(config, 'TARO_VOICE_NAME', '')}）")
                    else:
                        logger.info("太郎の声: VOICEVOX")
                except Exception as e:
                    logger.warning(f"読み上げを開始できませんでした: {e}")
            else:
                logger.info("読み上げ: オフ（TwitchTalkApp・棒読みちゃんを使う場合はこのまま）")

            # v4.66: 翻訳は読み上げ・太郎AIの起動状態とは別スイッチ
            self._start_translator(config, twitch, logger)

            logger.info("Twitch接続を開始します...")
            twitch.start()
            time.sleep(4)

            # 配信情報をTwitch APIから取得
            stream_info = twitch.get_stream_info()
            if stream_info:
                comment_gen.set_stream_info(stream_info)
                if stream_info.get('game_name'):
                    logger.info(f"📡 配信情報取得成功 - ゲーム: {stream_info['game_name']}")
                if stream_info.get('title'):
                    logger.info(f"📡 配信タイトル: {stream_info['title']}")
            else:
                logger.info("📡 配信情報取得なし（オフラインまたは未配信）")

            logger.info("音声認識を開始します...")
            audio.start()

            # v4.59: VCモード（2本目の耳）。用意だけして、聞き始めるのはボタンか声の命令で
            try:
                from vc_listener import VCListener, VCWhisper
                # v4.59: ふだんのVCの文字起こしは配信者用とは別のWhisperで（順番待ちで配信者の声が遅れないように）
                vc_model = getattr(config, 'VC_WHISPER_MODEL', 'medium')
                if vc_model:
                    vc_transcribe = VCWhisper(
                        vc_model, initial_prompt=getattr(config, 'VC_WHISPER_PROMPT', '')).transcribe
                else:
                    vc_transcribe = audio.transcribe_samples
                vc = VCListener(config, vc_transcribe, lanes.on_vc_speech)
                self.bot_instance["vc"] = vc
                lanes.set_vc_toggle(self._set_vc)
                # 合図が出たら、直近のVCを配信者用の精度の高いWhisperで聞き直す
                def _vc_recent_text(vc=vc, audio=audio):
                    a = vc.get_recent_audio()
                    return audio.transcribe_samples(a) if a is not None else ""
                lanes.set_vc_lookback(_vc_recent_text, lambda vc=vc: vc.listening)
                self.root.after(0, self._update_vc_ui)
                logger.info(f"VCモード: 準備OK（オフ。出力先「{vc.device_name}」を聞きます）")
            except Exception as e:
                logger.warning(f"VCモードを用意できませんでした: {e}")

            # v4.59: 太郎の声をVCに流すスイッチ（起動時はオフ。ボタンか声で切り替える）
            if self.bot_instance.get("read_aloud"):
                lanes.set_vc_talk_toggle(self._set_taro_vc)
                if getattr(config, 'TARO_VC_OUTPUT_DEVICE', ''):
                    logger.info(f"太郎の声をVCに流す準備OK（オフ。出力先「{config.TARO_VC_OUTPUT_DEVICE}」"
                                f"・音量{getattr(config, 'TARO_VC_VOLUME', 50)}%）")
            self.root.after(0, self._update_vc_ui)

            logger.info("bot が稼働中です。停止ボタンで停止します。")

            # 俳句・謎かけタイマー設定（15〜25分のランダム間隔）
            import random
            next_event_interval = random.randint(15 * 60, 25 * 60)
            last_event_time = [time.time()]
            used_event_words = []  # 今日の配信で使った単語リスト
            posted_haikus = []     # v4.51: 今日投稿した俳句（同じ句の連投防止）
            logger.info(f"[イベント] 次まで {next_event_interval // 60} 分")

            def _call_gemini_lite(prompt: str) -> str:
                """俳句・謎かけ用に生成する。
                v4.30: 上位モデル（GEMINI_MODEL_SMART）を使用。
                v4.42: 俳句は句点で終わらないのが正しいため尻切れ検問を免除"""
                result = comment_gen._call_gemini(prompt, smart=False, require_ending=False)
                return result or ""

            def _banned_event_words():
                """v4.59: 俳句・謎かけで使わせない言葉（config.EVENT_BANNED_WORDS、カンマ区切り）"""
                raw = getattr(config, 'EVENT_BANNED_WORDS', '') or ''
                return [w.strip() for w in raw.replace('、', ',').split(',') if w.strip()]

            def _banned_text():
                words = _banned_event_words()
                return f"・次の言葉は絶対に使わないこと（{', '.join(words)}）\n" if words else ""

            def _has_banned(text):
                return next((w for w in _banned_event_words() if w in text), None)

            def _do_haiku_event():
                """俳句イベント（v4.50: Lite・配信内容と関連付けない省エネ版）"""
                avoid_text = f"・次の言葉は使わないこと（{', '.join(used_event_words[-15:])}）\n" if used_event_words else ""
                avoid_text += _banned_text()
                prompt = (
                    "あなたはTwitchのゲーム配信を見ている常連視聴者「コメント太郎」です。\n"
                    "配信の雰囲気に合う俳句を自由に一句詠んでください。\n"
                    "【厳守】5・7・5の音節を必ず守ること。\n"
                    "・ゲーム・配信・季節など題材は自由\n"
                    f"{avoid_text}"
                    "・俳句の本文のみ出力（説明・コメント不要）"
                )
                haiku = _call_gemini_lite(prompt)
                # v4.59: 使わせない言葉が入っていたら作り直す（2回まで）。それでも入っていたら今回は詠まない
                for _ in range(2):
                    bad = _has_banned(haiku or "")
                    if not bad:
                        break
                    logger.info(f"[俳句] 使わない言葉「{bad}」が入っていたため作り直します: {haiku}")
                    haiku = _call_gemini_lite(prompt)
                if _has_banned(haiku or ""):
                    logger.info(f"[俳句] 使わない言葉が入ったままのため、今回は詠みません: {haiku}")
                    return
                if haiku and self.bot_running:
                    haiku = haiku.replace('\n', '　')
                    # v4.51: 同じ句の連投防止（同日中に投稿済みならスキップ）
                    normalized = haiku.replace('　', '').replace(' ', '')
                    if normalized in posted_haikus:
                        logger.info(f"[俳句] 同じ句のため投稿をスキップ: {haiku}")
                        return
                    posted_haikus.append(normalized)
                    message = f"ここで一句。「{haiku}」"
                    logger.info(f"[俳句] {message}")
                    twitch.send_comment(message)
                    self.log_queue.put(f"COMMENT:{message}")
                    words = [w for w in haiku.replace('　', ' ').split() if len(w) >= 2]
                    used_event_words.extend(words)

            def _do_nazokake_event():
                """謎かけイベント（v4.50: Lite・配信内容と関連付けない省エネ版）"""
                avoid_text = f"・次の言葉は使わないこと（{', '.join(used_event_words[-15:])}）\n" if used_event_words else ""
                avoid_text += _banned_text()
                prompt = (
                    "あなたはTwitchのゲーム配信を見ている常連視聴者「コメント太郎」です。\n"
                    "謎かけを一つ作ってください。面白さ・意外性を最優先にすること。\n"
                    "形式：「○○とかけて△△と解く、その心は／□□」\n"
                    "・「／」で前半と後半を必ず区切ること\n"
                    "・「どちらも〜」という当たり前の答えは絶対禁止\n"
                    f"{avoid_text}"
                    "・謎かけ本文のみ出力（説明不要）"
                )
                result = _call_gemini_lite(prompt)
                if _has_banned(result or ""):
                    logger.info(f"[謎かけ] 使わない言葉が入っていたため、今回は見送ります: {result}")
                    return
                if result and '／' in result and self.bot_running:
                    parts = result.strip().split('／', 1)
                    first = parts[0].strip()
                    second = parts[1].strip() if len(parts) > 1 else ""
                    first = first.replace('、その心は', '').replace('その心は', '').strip()
                    if first and second:
                        msg1 = f"謎かけいきます。「{first}、その心は」"
                        logger.info(f"[謎かけ前半] {msg1}")
                        twitch.send_comment_priority(msg1)
                        self.log_queue.put(f"COMMENT:{msg1}")
                        time.sleep(1)
                        msg2 = f"「{second}」"
                        logger.info(f"[謎かけ後半] {msg2}")
                        twitch.send_comment_priority(msg2)
                        self.log_queue.put(f"COMMENT:{msg2}")
                        all_text = first + " " + second
                        words = [w for w in all_text.replace('、', ' ').replace('。', ' ').split() if len(w) >= 2]
                        used_event_words.extend(words)

            # v4.59: 謎かけは NAZOKAKE_INTERVAL_MINUTES（既定120分）に1回。それ以外の回は俳句
            last_nazokake_time = [time.time()]

            # v4.20: 手帳の途中保存タイマー（クラッシュしても学習が消えない保険）
            autosave_interval = getattr(config, 'PROFILE_AUTOSAVE_SECONDS', 600)
            last_autosave = [time.time()]
            last_cost_report = [time.time()]  # v4.62: 料金の概算を30分ごとに記録へ

            while self.bot_running:
                time.sleep(1)

                # v4.10: 文脈レーンの切れ目検知（毎秒チェック）
                try:
                    lanes.tick()
                except Exception as e:
                    logger.error(f"[文脈レーン] tick処理エラー: {e}", exc_info=True)

                # v4.20: 手帳の途中保存
                if time.time() - last_autosave[0] >= autosave_interval:
                    last_autosave[0] = time.time()
                    try:
                        if comment_gen._profile_manager:
                            comment_gen._profile_manager.save()
                    except Exception:
                        pass

                # v4.62: 料金の概算を30分ごとに記録へ
                if time.time() - last_cost_report[0] >= 30 * 60:
                    last_cost_report[0] = time.time()
                    usage_meter.log_report(getattr(config, 'USD_JPY', 150), "起動から")

                # イベントタイマーチェック
                now = time.time()
                if (getattr(config, 'EVENTS_ENABLED', True)
                        and not lanes.is_quiet()  # v4.59: 「黙れ」の間は俳句・謎かけも待つ
                        and now - last_event_time[0] >= next_event_interval):
                    try:
                        kind = pick_event_kind(now, last_nazokake_time[0],
                                               getattr(config, 'NAZOKAKE_INTERVAL_MINUTES', 120),
                                               getattr(config, 'HAIKU_ENABLED', True))
                        if kind == "nazokake":
                            last_nazokake_time[0] = now
                            _do_nazokake_event()
                        elif kind == "haiku":
                            _do_haiku_event()
                    except Exception as e:
                        logger.warning(f"[イベント] 生成失敗: {e}")

                    last_event_time[0] = time.time()
                    next_event_interval = random.randint(15 * 60, 25 * 60)
                    if kind != "none":
                        logger.info(f"[イベント] 次まで {next_event_interval // 60} 分")

        except Exception as e:
            logging.getLogger("gui_bot").error(f"Bot実行エラー: {e}")
            import traceback
            logging.getLogger("gui_bot").error(traceback.format_exc())
        finally:
            self._cleanup_bot()

    # ------------------------------------------------------------
    # v4.59: VCモード
    # ------------------------------------------------------------
    def toggle_vc(self):
        vc = (self.bot_instance or {}).get("vc") if self.bot_running else None
        if vc is None:
            self._append_log("VCモードは「▶ 太郎＋読み上げ」か「▶ 太郎だけ」で起動中に使えます", "WARNING")
            return
        self.vc_btn.config(state="disabled")
        threading.Thread(target=lambda: self._set_vc(not vc.listening), daemon=True).start()

    def _set_vc(self, on: bool) -> bool:
        """VCを聞く／聞かない。ボタン・声の命令の両方から呼ばれる（別スレッドから呼んでよい）"""
        vc = (self.bot_instance or {}).get("vc")
        ok = bool(vc and vc.set_listening(on))
        self.root.after(0, self._update_vc_ui)
        return ok

    VC_TALK_OFF_TEXT = "VCに太郎の声: 流さない（声でも切替:「太郎、VCでしゃべって」「太郎、VCでは黙って」）"

    def toggle_taro_vc(self):
        ra = (self.bot_instance or {}).get("read_aloud") if self.bot_running else None
        if ra is None:
            self._append_log("太郎の声をVCに流すのは「▶ 太郎＋読み上げ」で起動中に使えます", "WARNING")
            return
        if not self._set_taro_vc(not ra.taro_vc_on):
            self._append_log("VCに流す出力先が空欄です。管理画面の「太郎の声をVCに流す出力先」を設定してください",
                             "WARNING")

    def _set_taro_vc(self, on: bool) -> bool:
        """太郎の声をVCに流す／流さない。ボタン・声の命令の両方から呼ばれる（別スレッドから呼んでよい）"""
        ra = (self.bot_instance or {}).get("read_aloud")
        ok = bool(ra and ra.set_taro_vc(on))
        self.root.after(0, self._update_vc_ui)
        return ok

    def _update_vc_talk_ui(self):
        ra = (self.bot_instance or {}).get("read_aloud") if self.bot_running else None
        if ra is None:
            self.vc_talk_btn.config(state="disabled", text="🗣 太郎の声をVCに流す", bg=self.colors["border"],
                                    fg=self.colors["text_dim"])
            self.vc_talk_label.config(text=self.VC_TALK_OFF_TEXT, fg=self.colors["text_dim"])
        elif ra.taro_vc_on:
            self.vc_talk_btn.config(state="normal", text="🗣 VCに流すのをやめる", bg=self.colors["success"],
                                    fg="white")
            self.vc_talk_label.config(text=f"● VCに太郎の声: 流しています（音量{ra.taro_vc_volume}%）",
                                      fg=self.colors["success"])
        else:
            self.vc_talk_btn.config(state="normal", text="🗣 太郎の声をVCに流す", bg=self.colors["border"],
                                    fg=self.colors["text"])
            self.vc_talk_label.config(text=self.VC_TALK_OFF_TEXT, fg=self.colors["text_dim"])

    def _update_vc_ui(self):
        self._update_vc_talk_ui()
        vc = (self.bot_instance or {}).get("vc") if self.bot_running else None
        if vc is None:
            self.vc_btn.config(state="disabled", text="🎧 VCを聞く", bg=self.colors["border"],
                               fg=self.colors["text_dim"])
            self.vc_label.config(text="VC: オフ（声でも切替:「太郎、VC聞いて」「太郎、VCはいいよ」）",
                                 fg=self.colors["text_dim"])
        elif vc.listening:
            self.vc_btn.config(state="normal", text="🎧 VCを聞くのをやめる", bg=self.colors["success"],
                               fg="white")
            self.vc_label.config(text="● VC: 聞いています（呼ばれたときだけ返事します）", fg=self.colors["success"])
        else:
            self.vc_btn.config(state="normal", text="🎧 VCを聞く", bg=self.colors["border"],
                               fg=self.colors["text"])
            self.vc_label.config(text="VC: オフ（声でも切替:「太郎、VC聞いて」「太郎、VCはいいよ」）",
                                 fg=self.colors["text_dim"])

    # ------------------------------------------------------------
    # v4.58: 読み上げテスト（OBSの音量合わせ用）
    # ------------------------------------------------------------
    READ_TEST_VIEWER = ("読み上げテスト", "読み上げのテストです。この声は配信に聞こえていますか？")
    READ_TEST_TARO = "ひげさん、音量どう？ちゃんと聞こえてる？"

    def run_read_aloud_test(self):
        """視聴者コメントの読み上げと太郎の声を1回ずつ流す。
        起動中なら動いている読み上げ係に並べる。止まっているなら一時的に読み上げ係を立ち上げて
        流し、終わったら片付ける（Twitchにはつながない・チャットには何も出ない）"""
        self.read_test_btn.config(state="disabled")
        threading.Thread(target=self._read_aloud_test_worker, daemon=True).start()

    def _read_aloud_test_worker(self):
        log = lambda msg, lv="INFO": self.root.after(0, self._append_log, msg, lv)
        temp_worker = None
        try:
            worker = (self.bot_instance or {}).get("read_aloud") if self.bot_running else None
            if worker is None:
                if "config" in sys.modules:
                    del sys.modules["config"]  # 保存したばかりの設定を読み直す
                import config
                from read_aloud import ReadAloudWorker
                log("🔊 読み上げテスト: 読み上げ係を一時的に起動します（VOICEVOXの起動に数秒かかります）")
                temp_worker = ReadAloudWorker(config, gemini_api_key=getattr(config, "GEMINI_API_KEY", ""))
                temp_worker.start()
                worker = temp_worker
                taro_voice = getattr(config, "TARO_VOICE_ENABLED", False)
            else:
                taro_voice = worker.taro_voice_enabled
            log("🔊 読み上げテスト: ①視聴者コメント（VOICEVOX）→ ②太郎の声（"
                + ("Gemini" if taro_voice else "VOICEVOX。Geminiの声は設定でオフ") + "）の順に流します")
            done = threading.Event()
            worker.enqueue_comment(*self.READ_TEST_VIEWER)
            worker.enqueue_taro(self.READ_TEST_TARO)
            worker.enqueue_done_marker(done)
            if done.wait(timeout=60):
                log("🔊 読み上げテスト: 終わりました。OBSの「太郎の読み上げ」のメーターが動いたか確認してください")
            else:
                log("🔊 読み上げテスト: 60秒たっても終わりませんでした", "WARNING")
        except Exception as e:
            log(f"🔊 読み上げテストに失敗: {e}", "WARNING")
        finally:
            if temp_worker is not None:
                try:
                    temp_worker.stop()
                except Exception:
                    pass
            self.root.after(0, lambda: self.read_test_btn.config(state="normal"))

    @staticmethod
    def _apply_run_mode(config, mode: str):
        """v4.57: 起動ボタンの種類を設定値に反映する"""
        if mode == "read_only":
            config.TARO_AI_ENABLED = False
            config.READ_ALOUD_ENABLED = True
        elif mode == "taro_only":
            config.TARO_AI_ENABLED = True
            config.READ_ALOUD_ENABLED = False
        else:  # hybrid
            config.TARO_AI_ENABLED = True
            config.READ_ALOUD_ENABLED = True

    def _start_translator(self, config, twitch, logger):
        """v4.66: 起動モードとは無関係に、設定がオンならチャット翻訳係を動かす。"""
        if not getattr(config, 'TRANSLATION_ENABLED', False):
            logger.info("チャット翻訳: オフ")
            return None
        try:
            from translator import TranslatorWorker
            translator = TranslatorWorker(config, send_func=twitch.send_translation)
            translator.start()
            twitch.set_translator_worker(translator)
            self.bot_instance["translator"] = translator
            reverse = " / 日本語→英語もオン" if getattr(
                config, 'TRANSLATE_JAPANESE_TO_ENGLISH', False) else ""
            logger.info(f"チャット翻訳: 外国語→日本語 オン{reverse}（訳は読み上げません）")
            return translator
        except Exception as e:
            logger.warning(f"チャット翻訳を開始できませんでした: {e}")
            return None

    def _run_read_only(self, config, TwitchModule, logger):
        """v4.57: 読み上げだけ動かす（太郎のAIコメント・マイクの聞き取り・俳句・ギミックは動かさない）。
        Twitchの受信と読み上げ係を起動する。v4.66から翻訳がオンなら訳だけは投稿する。
        _run_bot の try の中から呼ばれるので、終了時の後片付け（_cleanup_bot）はそちらで行われる"""
        logger.info("=" * 50)
        logger.info("AIコメント太郎 v4.67 を「読み上げだけ」で起動します")
        usage_meter.reset()  # v4.62: 料金の概算はこの起動から数える
        logger.info("（AIのコメント・マイクの聞き取り・俳句/謎かけ・ギミック参加は動かしません）")
        logger.info(f"チャンネル: #{config.CHANNEL_NAME}")
        logger.info("=" * 50)

        # 太郎が投稿する経路を止める（ギミック参加はTwitch受信側で動くため明示的に切る）
        config.GIMMICK_ENABLED = False

        from read_aloud import ReadAloudWorker
        twitch = TwitchModule(config)
        self.bot_instance = {"twitch": twitch}
        read_aloud = ReadAloudWorker(config, gemini_api_key=getattr(config, 'GEMINI_API_KEY', ''))
        read_aloud.start()
        twitch.set_read_aloud_worker(read_aloud)
        self.bot_instance["read_aloud"] = read_aloud
        logger.info("読み上げ: オン（日本語=VOICEVOX / 英語・中国語=Gemini TTS）")
        BotGUI._start_translator(self, config, twitch, logger)

        logger.info("Twitch接続を開始します...")
        twitch.start()
        logger.info("読み上げで稼働中です。翻訳は設定のオン／オフに従います。停止ボタンで停止します。")
        while self.bot_running:
            time.sleep(1)

    def _update_state_display(self, comment_gen):
        """会話ステートをGUIに表示する"""
        try:
            state = comment_gen._conversation_state
            turns = comment_gen._current_topic_turns
            max_turns = comment_gen._max_turns

            state_names = {
                "idle": "待機中",
                "topic_raised": "話題を振った",
                "waiting_reply": "返事待ち",
                "deepening": f"深掘り中 ({turns}/{max_turns}往復)",
                "landing": "着地中",
                "cooldown": "クールダウン中",
            }
            state_name = state_names.get(state.value, state.value)
            self.root.after(0, lambda: self.state_label.config(text=state_name))
        except Exception:
            pass

    def _cleanup_bot(self):
        """Botを停止してリソースを解放する"""
        try:  # v4.62: この起動でかかった料金の概算を記録に残す
            import config as _cfg_cost
            usage_meter.log_report(getattr(_cfg_cost, 'USD_JPY', 150), "今回の起動")
        except Exception:
            pass
        if self.bot_instance:
            try:
                if self.bot_instance.get("audio"):  # v4.57: 読み上げだけのときは無い
                    self.bot_instance["audio"].stop()
            except Exception:
                pass
            # v4.66: Gemini待ちの途中でも、停止後に訳を送らないようTwitchより先に止める
            try:
                if self.bot_instance.get("translator"):
                    self.bot_instance["translator"].stop()
            except Exception:
                pass
            try:
                self.bot_instance["twitch"].stop()
            except Exception:
                pass
            # v4.59: VCを聞くのをやめる
            try:
                if self.bot_instance.get("vc"):
                    self.bot_instance["vc"].stop()
            except Exception:
                pass
            # v4.57: 読み上げ係と、太郎が起動したVOICEVOXエンジンを止める
            try:
                if self.bot_instance.get("read_aloud"):
                    self.bot_instance["read_aloud"].stop()
            except Exception:
                pass
            self.bot_instance = None

        self.bot_running = False
        self.root.after(0, self._update_ui_stopped)

    def _update_ui_stopped(self):
        for btn in self.start_btns.values():
            btn.config(state="normal", bg=self.colors["accent"], fg="white")
        self._update_vc_ui()
        self.stop_btn.config(state="disabled", bg=self.colors["border"],
                             fg=self.colors["text_dim"])
        self.status_badge.config(text="● 停止中", fg=self.colors["danger"])
        self.state_label.config(text="待機中")

    def stop_bot(self):
        """Botを停止する"""
        if not self.bot_running:
            return
        self._append_log("停止中...", "INFO")

        # プロフィールを保存（成長型プロフィール）
        if self.bot_instance and self.bot_instance.get("comment_gen"):
            try:
                self.bot_instance["comment_gen"].reset_history()
                self._append_log("✓ プロフィールを保存しました", "INFO")
            except Exception as e:
                self._append_log(f"プロフィール保存失敗: {e}", "WARNING")

        self.bot_running = False
        self.root.after(2000, lambda: self._append_log("✓ Botを停止しました", "INFO") if not self.bot_running else None)

    def clear_log(self):
        self.log_text.config(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.config(state="disabled")

    def _append_log(self, message: str, level: str = "INFO"):
        self.log_text.config(state="normal")

        # コメント送信は紫色で強調
        if message.startswith("COMMENT:"):
            comment = message[8:]
            self.log_text.insert("end", f"💬 コメント: {comment}\n", "COMMENT")
        elif "[フィルター]" in message:
            self.log_text.insert("end", message + "\n", "FILTER")
        else:
            tag = level if level in ("ERROR", "WARNING", "DEBUG") else "INFO"
            self.log_text.insert("end", message + "\n", tag)

        self.log_text.see("end")
        self.log_text.config(state="disabled")

    def _start_log_polling(self):
        """ログキューを定期的にチェックしてGUIに表示する"""
        try:
            while True:
                message = self.log_queue.get_nowait()
                if message.startswith("COMMENT:"):
                    self._append_log(message, "COMMENT")
                elif "[ERROR]" in message:
                    self._append_log(message, "ERROR")
                elif "[WARNING]" in message:
                    self._append_log(message, "WARNING")
                elif "[DEBUG]" in message:
                    self._append_log(message, "DEBUG")
                else:
                    self._append_log(message, "INFO")
        except queue.Empty:
            pass

        # APIリクエスト数を更新
        self._update_api_counter()

        self.root.after(200, self._start_log_polling)

    def _update_api_counter(self):
        """APIリクエスト数カウンターを更新する"""
        try:
            if not self.bot_running or not hasattr(self, 'bot_instance'):
                return
            comment_gen = self.bot_instance.get('comment_gen')
            if comment_gen is None:
                return
            import time
            now = time.time()
            # 直近1分間のリクエスト数をカウント
            recent = [t for t in comment_gen.api_request_times if now - t < 60]
            count = len(recent)
            limit = 15
            # 色を変える：10以上は警告色、全満は危険色
            if count >= limit:
                color = self.colors["danger"]
            elif count >= 10:
                color = "#ffd93d"  # 黄色
            else:
                color = self.colors["text"]
            self.api_count_label.config(
                text=f"{count} / {limit}",
                fg=color
            )
        except Exception:
            pass

    def on_close(self):
        if self.bot_running:
            if messagebox.askyesno("確認", "Botが稼働中です。停止して終了しますか？"):
                self._cleanup_bot()
                self.root.after(1500, self._force_exit)
        else:
            self._force_exit()

    def _force_exit(self):
        """プロセスを完全に終了する"""
        try:
            self.root.destroy()
        except Exception:
            pass
        import os
        os._exit(0)


def main():
    # GUIアプリのディレクトリをPythonパスに追加
    app_dir = os.path.dirname(os.path.abspath(__file__))
    if app_dir not in sys.path:
        sys.path.insert(0, app_dir)

    root = tk.Tk()
    app = BotGUI(root)
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    root.mainloop()


if __name__ == "__main__":
    main()
