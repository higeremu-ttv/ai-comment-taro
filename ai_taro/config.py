"""
設定ファイル v4.11
個人設定は taro_secrets.py に分離しました。
このファイルはGitHubで管理されます（毎回上書きOK）。
"""

import importlib.util
import os
import sys

# 個人設定ファイルを読み込む
# v4.0: ファイル名を taro_secrets.py に変更（Python標準の secrets モジュールと
# 名前衝突し、faster-whisper等のライブラリが起動できなくなるため）
# 旧名 secrets.py もフォールバックで読めるが、Whisperが動かないため要リネーム
_base_dir = os.path.dirname(os.path.abspath(__file__))
_secrets_path = os.path.join(_base_dir, "taro_secrets.py")
_legacy_path = os.path.join(_base_dir, "secrets.py")

if os.path.exists(_secrets_path):
    pass  # 新名を使用
elif os.path.exists(_legacy_path):
    _secrets_path = _legacy_path
    import warnings
    warnings.warn(
        "【要対応】secrets.py を taro_secrets.py にリネームしてください。"
        "旧名のままだとPython標準ライブラリと衝突し、Whisper音声認識が起動できません。"
    )
else:
    raise RuntimeError(
        "taro_secrets.py が見つかりません。\n"
        "secrets_sample.py をコピーして taro_secrets.py を作成し、\n"
        "APIキー・トークン等を設定してください。"
    )
_spec = importlib.util.spec_from_file_location("_user_secrets", _secrets_path)
_s = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_s)

def _get(key, default=None):
    return getattr(_s, key, default)

OPENAI_API_KEY = _get("OPENAI_API_KEY", "")  # v4.40: 外部AI用（任意）
_bot_token_raw = _get("BOT_TOKEN", "")
BOT_TOKEN = "oauth:" + _bot_token_raw.replace('oauth:', '') if _bot_token_raw else ""
BOT_NICK = _get("BOT_NICK", "")
CHANNEL_NAME = _get("CHANNEL_NAME", "")
GEMINI_API_KEY = _get("GEMINI_API_KEY", "")
AI_NAME = _get("AI_NAME", "AIコメント太郎")
VIEWER_COMMAND_PREFIX = _get("VIEWER_COMMAND_PREFIX", "!AIコメント太郎")
MICROPHONE_INDEX = 1
EXCLUDED_ACCOUNTS = _get("EXCLUDED_ACCOUNTS", "moobot,fossabot")
STREAMER_NAME = _get("STREAMER_NAME", "")
STREAMER_TOKEN = _get("STREAMER_TOKEN", "")
TWITCH_CLIENT_ID = _get("TWITCH_CLIENT_ID", "")
TWITCH_CLIENT_SECRET = _get("TWITCH_CLIENT_SECRET", "")
REACTION_BOT_ACCOUNTS = _get("REACTION_BOT_ACCOUNTS", "nightbot,streamelements")

# ============================================================
# Gemini API 設定（v4.30: 二段構え）
# ============================================================
# 相槌用（文脈レーン・ちょっかい・ボット通知など、回数が多い軽い仕事）
GEMINI_MODEL = "gemini-2.5-flash-lite"
# 料金の概算を円にするときの為替（1ドル何円か）。2026-10 時点の目安。記録の [費用] に使うだけ
USD_JPY = 157

# 会話用（呼びかけ・会話モード・視聴者コマンド・名指し反応・俳句/謎かけ）
# 2.5 Flash はLiteより賢く、無料枠も別勘定（2026年7月時点で約1500回/日）。
# 上位モデルに差し替え可能（将来の課金オプション）:
#   例: "gemini-3.5-flash" / "gemini-3.1-pro"（どちらも有料・APIキーの課金設定が必要）
# 空文字にすると相槌用と同じモデルを使う（従来のv4.20相当の動き）
GEMINI_MODEL_SMART = "gemini-2.5-flash"

# 会話用モデルの出力トークン予算（v4.41）
# 2.5 Flash以上は「考えてから話す」思考型モデルで、頭の中の下書き（思考トークン）も
# この予算から消費する。300のままだと下書きで予算が尽きて返答が尻切れになる
# （v4.40の実戦で発生）。思考分を見込んで大きめに取る。
SMART_MAX_TOKENS = 2048

# ============================================================
# マルチAI対応（v4.40 / 上位オプション）
# ============================================================
# 会話用AIの接続先。"gemini"（標準・無料枠）または "openai"（OpenAI互換の外部AI）
# "openai" にすると、呼びかけ・会話モード・視聴者対応・俳句が外部AIになる。
# 相槌（文脈レーン等）は常にGemini Lite（無料）のまま。失敗時も自動でLiteに退避。
SMART_PROVIDER = "gemini"

# OpenAI互換APIの接続先URL（SMART_PROVIDER="openai" のときのみ使用）
#   OpenAI:       https://api.openai.com/v1
#   OpenRouter:   https://openrouter.ai/api/v1   （Claude等100種以上の窓口）
#   Ollama(自PC): http://localhost:11434/v1      （無料・APIキー不要）
OPENAI_BASE_URL = "https://api.openai.com/v1"

# 使用するモデル名（例: gpt-4o-mini / anthropic/claude-sonnet-4.5 / llama3 等）
OPENAI_MODEL = "gpt-4o-mini"

# ※APIキーは taro_secrets.py の OPENAI_API_KEY に設定（GUIからも入力可）

# ============================================================
# 音声認識設定
# ============================================================
MICROPHONE_ENERGY_THRESHOLD = 300
SPEECH_PAUSE_THRESHOLD = 2.0

# ============================================================
# 発言フィルター設定
# ============================================================
# ============================================
# 音声認識エンジン設定（v4.0）
# ============================================
# "whisper": faster-whisper（ローカルGPU/CPU・課金なし・高精度）※推奨
# "google" : Google Web Speech API（従来方式）
# whisperの初期化に失敗した場合は自動でgoogleにフォールバックします
SPEECH_ENGINE = "whisper"

# Whisperモデルサイズ: tiny / base / small / medium / large-v3 / large-v3-turbo
# RTX 4080 SUPERなら medium 推奨（VRAM約2.5GB・ゲームと同居可）
# さらに精度が欲しければ large-v3（VRAM約5GB）
# v4.56: large-v3-turboに変更（精度と速度の両立を狙い実配信で試験中。聞き取りが悪化したらmediumに戻す）
WHISPER_MODEL_SIZE = "large-v3-turbo"

# 使用デバイス: "auto"（CUDA→CPUの順で自動選択） / "cuda" / "cpu"
WHISPER_DEVICE = "auto"

# 認識精度を上げるための語彙ヒント（配信でよく出る固有名詞を書いておく）
WHISPER_INITIAL_PROMPT = "Twitchのゲーム配信。太郎、コメント太郎、フォートナイト、ビクロイ、オリジンパス、抽出、ナイスファイト、ぶり大根、しらす姐さん、ターボさん、あおちゃん、まゆぽん、などの言葉が出ます。"

SPEECH_MIN_LENGTH = 4
UNRECOGNIZED_THRESHOLD = 6
INCOMPLETE_SPEECH_MERGE_ENABLED = True
INCOMPLETE_SPEECH_WAIT_SECONDS = 8
VC_COMMAND_WORDS = "右,左,上,下,行くぞ,行け,止まれ,待って,待て,来い,来て,頼む,お願い,了解,りょ,りょーかい,おけ,おっけー,OK,ok,yes,no,はい,いいえ,うん,いや,ちょっと待って,ちょい待ち,ちょっと,集合,解散,突撃,撤退,カバー,カバーして,蘇生,蘇生して,回復,回復して,ゴー,ゴーゴー,ストップ,バック,前,後ろ"

# ============================================================
# 会話ステート管理設定
# ============================================================
# 2026-11-06 配信者「会話の数を減らしたい」→ 3→2（3往復目は聞き取りの崩れた発言への返事が多かった）
CONVERSATION_MAX_TURNS = 2
TOPIC_COOLDOWN_SECONDS = 60
TOPIC_END_KEYWORDS = "そうね,うん,なるほど,そっか,そうか,確かに,ですね,そうですね,わかった,了解,りょ,おけ,まあね,そうだね,そうだよね,そうかも,そうかもね"

# ============================================================
# タイミング制御設定
# ============================================================
# v4.10: COMMENT_COOLDOWN_SECONDS は「文脈レーンの最低コメント間隔」の意味に
# なりました。呼びかけ・視聴者コマンドなどの即時レーンはこの間隔を無視します。
# 2026-10-24 配信者「発言回数が多すぎる」→ 45→90秒（10/20配信は文脈コメントの間隔の中央値61秒・1時間に約65件）
# 2026-11-06 配信者「もうちょっと減らしたい」→ 90→150秒（11/03配信は約73分で投稿59件、うち文脈コメント31件）
COMMENT_COOLDOWN_SECONDS = 150
COMMENT_RETRY_COUNT = 0
COMMENT_RETRY_INTERVAL = 5
SILENCE_COMMENT_THRESHOLD = 120
SPEECH_RESPONSE_DELAY = 3
MAX_SPEECH_CONTEXT_CHARS = 500

# ============================================================
# 二レーン化設定（v4.10 / Phase 2）
# ============================================================
# 会話の切れ目とみなす無音秒数。配信者が喋り終えてこの秒数静かになったら、
# 貯めた文脈からコメントを1つ生成する。静かすぎると感じたら下げる（5など）
CONTEXT_GAP_SECONDS = 7

# 普通の視聴者コメント（太郎宛てでないもの）に「ちょっかい」をかける確率（0.0〜1.0）
CHOKKAI_PROBABILITY = 0.25

# ちょっかい同士の最低間隔（秒）
CHOKKAI_MIN_INTERVAL = 120

# 送信キューの連投防止間隔（秒）。ペース管理はレーン側が持つため、ここは
# 「物理的に連続送信しない」ための最低限の値でよい
SEND_MIN_INTERVAL_SECONDS = 2

# --- v4.11: 薄い材料でのオウム返し防止 ---
# 文脈メモの合計がこの文字数未満なら、生成を見送って材料が貯まるのを待つ
CONTEXT_MIN_CHARS = 12
# ただし最初の発言からこの秒数が経ったら、薄くても生成する（反応しなさすぎ防止）
CONTEXT_FORCE_AFTER_SECONDS = 120
# 同じ材料で生成に失敗したら何回で見送るか（無限再挑戦によるAPI無駄撃ち防止）
CONTEXT_MAX_RETRY = 2

# --- v4.20: 手帳2.0 ---
# 手帳（learned_profile.json）を配信中に自動保存する間隔（秒）
# クラッシュや強制終了でその日の学習が消えるのを防ぐ
PROFILE_AUTOSAVE_SECONDS = 600

# --- v4.30: 会話継続モード ---
# 「太郎、〜」への応答後、この秒数以内の発言は会話の続きとして即応答する
# （キャッチボール成立のため。往復数の上限は CONVERSATION_MAX_TURNS と共用）
CONVERSATION_WINDOW_SECONDS = 30

# ============================================================
# 取材・記憶・検索設定（v4.50）
# ============================================================
# 呼び名の取材: 呼び名が未設定の視聴者に太郎が「なんてお呼びすれば？」と質問する
INTERVIEW_ENABLED = True
INTERVIEW_MAX_PER_STREAM = 3     # 1配信で質問する人数の上限
INTERVIEW_ANSWER_WINDOW = 120    # 回答を待つ秒数

# 「覚えて」コマンド: 呼びかけにこの語が含まれると直近の会話から手帳へ即時記録
REMEMBER_TRIGGERS = "覚えて,覚えた？,覚えた?,メモして,記録して"
# 記録の取り消し: 直前に覚えた内容を取り消す
FORGET_TRIGGERS = "登録しないで,覚えないで,取り消して"

# 検索機能（v4.50で復活）: 呼びかけにこの語が含まれるとGoogle検索して答える
# 例:「太郎、フォートナイトの新シーズンについて調べて」
# ※検索は特殊な課金（無料枠超過後は1回数円）のため、請求が気になったらFalseに
SEARCH_ENABLED = True
SEARCH_TRIGGERS = "調べて,検索して,ググって,について教えて"

# 名指し反応に会話用モデルを使うか（False=Liteで節約・掛け合いの質は少し落ちる）
MENTION_USE_SMART = True

# 俳句・謎かけイベント（v4.50: Lite・配信内容と関連付けない省エネ版に変更）
# 俳句・謎かけをするか。2026-10-30 配信者の指示「俳句も謎かけももういい」で停止
EVENTS_ENABLED = False
# 謎かけを何分に1回にするか（それ以外の回は俳句。0で謎かけなし）。2026-10-08 配信者の指示で2時間に1回
NAZOKAKE_INTERVAL_MINUTES = 120
# 俳句を詠むか（False で謎かけだけ）。2026-10-30 配信者の指示「俳句はもう詠まなくていい」
HAIKU_ENABLED = False
# 太郎を黙らせる言葉（配信者のマイク。カンマ区切り）。聞こえたら QUIET_SECONDS 秒のあいだ投稿しない。
# 黙っている間も「太郎」と呼べばすぐ戻る（2026-10-06 配信者の指示「しゃべりすぎの時は黙れと言う」）
QUIET_WORDS = "黙れ,だまれ"
QUIET_SECONDS = 180

# 俳句・謎かけで使わせない言葉（カンマ区切り。管理画面で変更可）。
# 「夜霧」: 同じ言葉ばかり詠むため（2026-10-06 配信者の指示）
EVENT_BANNED_WORDS = "夜霧"

# 太郎のしゃべり方（方言）。例: 名古屋弁、関西弁。空欄でいつもの話し方（管理画面で変更可）
TARO_DIALECT = ""

# ============================================================
# ゲーム画面認識設定
# ============================================================

# ============================================================
# 他の視聴者コメント監視設定
# ============================================================
CHAT_ACTIVITY_MUTE_ENABLED = True
CHAT_ACTIVITY_THRESHOLD = 3
CHAT_ACTIVITY_WINDOW_SECONDS = 60
CHAT_QUIET_RESUME_SECONDS = 30

# ============================================================
# AI キャラクター設定
# ============================================================
AI_DIRECT_MAX_TOKENS = 300
COMMENT_MAX_TOKENS = 300

# ============================================================
# 視聴者コマンド設定
# ============================================================
VIEWER_COMMANDS_ENABLED = True
COMMAND_HELLO_ENABLED = True
COMMAND_STATUS_ENABLED = True

# ============================================================
# ログ設定
# ============================================================
LOG_LEVEL = "INFO"
LOG_FILE = "twitch_bot.log"

# ============================================================
# NGワードフィルター設定
# ============================================================

# 音声認識結果またはコメントにこれらのワードが含まれていた場合はコメントしない
# Twitchの規約違反ワードや意図しない誤変換対策
# カンマ区切りで追加可能
NG_WORDS = (
    # 性的表現
    "セックス,エッチ,ポルノ,アダルト,エロ,淫ら,性交,射精,勃起,オナニー,マスターベーション,"
    "ちんこ,チンコ,ペニス,まんこ,マンコ,ヴァギナ,バギナ,クリトリス,アナル,肛門,"
    "おっぱい,胸触,痴漢,強姦,レイプ,輪姦,売春,買春,援交,援助交際,ソープ,"
    "下半身,股間,陰部,性器,裸,全裸,半裸,脱いで,脱げ,"
    # 暴力・ヘイト表現
    "殺す,殺せ,死ね,死んで,ぶっ殺,消えろ,うせろ,"
    "テロ,爆弾,爆破,虐殺,暴行,傷害,"
    # 差別表現
    "障害者,チョン,朝鮮,ユダヤ,黒人差別,ニガー"
)

# ============================================================
# 視聴者コメント・ボット通知への反応設定
# ============================================================

# 視聴者コメントに反応するか（v4.10: ちょっかい機能のON/OFFスイッチ。
# 太郎への名指しコメントはこの設定に関わらず常に返答する）
VIEWER_COMMENT_REACTION_ENABLED = True

# v4.10: 反応の頻度は CHOKKAI_PROBABILITY / CHOKKAI_MIN_INTERVAL（上記）で調整

# 反応するボットアカウント（お知らせ系）カンマ区切り
REACTION_BOT_ACCOUNTS = "streamelements,frostytools"

# ============================================================
# 読み上げ（v4.57: 棒読みちゃん・TwitchTalkAppの代わりに太郎が読む）
# ============================================================
# 次の2つは、GUIの起動ボタン（▶ 太郎＋読み上げ / ▶ 読み上げだけ / ▶ 太郎だけ）で
# 起動のたびに上書きされる。ここの値はGUIを使わずに動かすときだけ効く。
# 太郎（AIのコメント・マイクの聞き取り・俳句/謎かけ・ギミック参加）を動かすか。
# False なら「読み上げだけ」（太郎はチャットに投稿しない）
TARO_AI_ENABLED = True

# 視聴者コメントを太郎が読み上げるか（日本語=VOICEVOX、英語=Gemini TTS）。
# TwitchTalkApp・棒読みちゃんと同時に使うと二重に読まれるので、どちらか片方だけにする。
READ_ALOUD_ENABLED = False

# VOICEVOXエンジン（画面なし）の場所。太郎が起動・終了に合わせて動かす
VOICEVOX_ENGINE_PATH = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "VOICEVOX", "vv-engine", "run.exe")

# 英語コメントを読むGemini TTSの声（2026-09-29 おじさんが5つ聞き比べて Puck を選んだ）
READ_ALOUD_ENGLISH_VOICE = "Puck"

# 太郎の発言をGeminiの声で読む（オフなら視聴者コメントと同じVOICEVOXで読む）
# 費用の目安: 軽量版で発言1回約0.13円、1配信200回で約26円（2026-10-01の料金。2027年1月から倍）
TARO_VOICE_ENABLED = False

# 太郎の声（2026-09-29 14候補を聞き比べて決定。口調は2026-09-30に3案から選び直し
# ＝「憎たらしい」系は皮肉っぽすぎたため。管理画面の「太郎の声の口調」で変更可）
TARO_VOICE_NAME = "Algieba"
# 2026-10-01 軽量版に切り替え（上位版は1日100回の上限があり、切り替わっても聞いて差が分からなかったため。
# 料金は上位版の3分の2）。上位版に戻すなら "gemini-3.8-flash-tts" にし、下の2行も入れ替える
TARO_VOICE_MODEL = "gemini-3.8-flash-lite-tts"
# 軽量版が失敗したときに作り直すモデル（上限は別枠）。それも失敗したらVOICEVOX
TARO_VOICE_FALLBACK_MODEL = "gemini-3.8-flash-tts"
# 太郎の声（最初に使うモデル）を1分に何回まで使うか。超えそうなときは断られる前に予備のモデルで作る
# （管理画面で変更可。0で数えない。上位版を使うときは、上限1分10回なので8）
TARO_VOICE_MAX_PER_MINUTE = 0
TARO_VOICE_STYLE = "親しい友達にツッコむような、ちょっと生意気で空気読めてない口調で"

# 太郎の声の言語（日本語固定の方が自然と判定。2026-09-30）
TARO_VOICE_LANGUAGE = "ja-JP"

# 太郎の声にするときだけの読み替え（チャットの文は変えない）。「元=読み」をカンマ区切り
# ひげさん→ヒゲさん: ひらがなだとイントネーションがおかしかったため（4通り聞き比べ、2026-09-30）
TARO_VOICE_REPLACE = "ひげさん=ヒゲさん"

# 太郎の声の読み方の指示（口調の後ろに付けてGeminiに別枠で渡す。声には出ない）
# Geminiは文ごとに抑揚が揺れるため、アクセントを言葉で指示する（頭高/平板を聞き比べて平板を選択、2026-09-30）
TARO_VOICE_PRONUNCIATION = "「ヒゲさん」は「ヒ」を低く、「ゲさん」を高く平らに読む（平板アクセント）"

# ============================================================
# VCモード（v4.59: ゲーム内VCの声を太郎の2本目の耳で聞く）
# ============================================================
# 起動時は必ずオフ。GUIの「🎧 VC」ボタンか、声（「太郎、VC聞いて」「太郎、VCはいいよ」）で切り替える。
# フォートナイトの設定で「ボイスチャットの出力デバイス」を下の出力先にしておくこと。
# 聞いた内容はパソコンの中で文字にし、太郎が呼ばれて返事をするときだけGeminiに送る（手帳には残さない）
VC_DEVICE_NAME = "Voice Chat"      # 横取りして聞くWindowsの出力先（名前の一部でよい）
VC_ENERGY_THRESHOLD = 0.01         # これより大きい音を「話している」とみなす（小さくすると拾いやすい）
VC_END_SILENCE_SECONDS = 0.8       # この秒数静かになったら1発言の区切り
VC_MIN_CHARS = 4                   # これより短い聞き取り結果は無視
VC_REPLY_COOLDOWN = 20             # VCで呼ばれて返事したあと、次に返事するまでの最短秒数
VC_ANNOUNCE = True                 # 声で切り替えたとき、チャットで「了解」と返すか
VC_CONVERSATION_WINDOW = 20        # VCで呼ばれて返事した後、この秒数は名前なしでも返事する（会話モード）
# 会話モードで続ける最大往復数（呼ばれた1回目を含む）。1＝呼ばれたときに1回だけ返事する。
# 3だと無関係な発言にも同じ話題で返事を続け、仲間に「なんで同じこと何回も言ってるんだろう」と言われた（2026-10-06）
VC_CONVERSATION_MAX_TURNS = 1
# VCで「太郎」と聞こえても、精度の高い聞き直しに太郎の名前・合図が無ければ返事しない（聞き間違い対策）
VC_VERIFY_CALL = True
# 太郎が返事する合図: VCで「太郎」と呼ぶ／「返事して」「返事してくれない」「無視」等（VCからでもマイクからでも）
# マイクからは「VCに返事して」「今のVC聞いてた？」でも可。合図が出たら直近の音をさかのぼって聞き直す
VC_LOOKBACK_SECONDS = 30           # 合図が出たとき、何秒さかのぼってVCを聞き直すか
VC_WHISPER_MODEL = "medium"        # ふだんのVCの文字起こし用Whisper（配信者用とは別。""なら配信者用を共用）
# 太郎の発言をVCの仲間にも聞かせる（VCモードがオンのときだけ）。視聴者コメントの読み上げは流さない。
# 太郎の声を下の出力先にも同時に鳴らすので、Wave Linkでこの出力先を「VC用のミックス」だけに入れ、
# フォートナイトのマイク（入力デバイス）をそのミックスにしておくこと。""なら流さない
# 太郎の声をVC用に鳴らすWindowsの出力先（名前の一部でよい）
TARO_VC_OUTPUT_DEVICE = ""
# 太郎の声の大きさ（%。視聴者コメントの読み上げと同じ大きさが100）。太郎の声だけ変わる。管理画面で変更可
TARO_VOICE_VOLUME = 100
# VCに流す太郎の声の大きさ（%。配信の太郎の声が100）。VC用の音だけ変わり、おじさんのマイクは変わらない
TARO_VC_VOLUME = 50
VC_WHISPER_PROMPT = "ゲームのボイスチャットの会話。太郎、返事して、返事してくれない、無視、フォートナイト、ナイス、などの言葉が出ます。"

# 読み上げの声の大きさをそろえる（VOICEVOXとGeminiで大きさが違い、Geminiはセリフごとにもばらつくため）
# 全部の声を同じ平均の大きさ（dBFS。0が最大、数字が小さいほど静か）にしてから鳴らす。
# 全体の音量はOBSの「コメント太郎読み上げ」のつまみで合わせる。-21 はVOICEVOXの素の大きさとほぼ同じ
READ_ALOUD_NORMALIZE = True
READ_ALOUD_TARGET_DBFS = -21.0

# 日本語はこの文字数を超えたら「以下略」（0で切らない）。管理画面で変更可
# 棒読みちゃん時代は30。「150文字でもいい、そこまで来ない」（2026-09-30）で150に
READ_ALOUD_MAX_CHARS_JA = 150

# 読み上げ待ちがこの件数を超えたら、新しいコメントは読まずに捨てる（荒らし・大量コメント対策）
READ_ALOUD_MAX_QUEUE = 50

# ============================================================
# チャット翻訳（v4.66: 読み上げ・太郎AIの起動状態とは別に動く）
# ============================================================
# 外国語コメントを日本語に訳して、太郎のアカウントから投稿する
TRANSLATION_ENABLED = False
# 上がオンのとき、日本語コメントも英語に訳す。オフなら日本語はGeminiを呼ばずに飛ばす
TRANSLATE_JAPANESE_TO_ENGLISH = False
# {language_tag}: 英語なら空、英語以外なら「・スペイン語」等。{language} で常に言語名も使用可
TRANSLATION_FORMAT = "[訳{language_tag}] {name}: {text}"
# 翻訳しない短い決まり文句（カンマ区切り。大文字・小文字・記号の違いは無視）
TRANSLATION_SKIP_PHRASES = "gg,lol,www,888,草"
# 翻訳待ちがこの件数を超えたら、新しいコメントは翻訳しない
TRANSLATION_MAX_QUEUE = 50

# ============================================================
# ギミック参加設定（v4.53）
# ============================================================
# ボット告知にギミック単語が含まれていたら、太郎が少し間を置いて
# 「その単語だけ」をチャットに投稿して遊びに参加する。AIを呼ばないのでコストゼロ。
# 告知ボットを「除外アカウント」に入れていても、この機能は別系統なので動く。
GIMMICK_ENABLED = True

# 参加する単語（カンマ区切り）。たぬえさ等でコマンドを増やしたらここに足す
GIMMICK_WORDS = "行進,ランダム,おなかすいた"
# 告知の中の別の書き方（「別の書き方=投稿する単語」をカンマ区切り）。空白・記号・カタカナ/ひらがなの違いは自動で吸収する
GIMMICK_ALIASES = "お腹すいた=おなかすいた,お腹空いた=おなかすいた,おなか空いた=おなかすいた,おなかがすいた=おなかすいた,お腹がすいた=おなかすいた,お腹が空いた=おなかすいた,はらへった=おなかすいた,腹減った=おなかすいた"

# どのアカウントの告知を見るか（カンマ区切り）
GIMMICK_ANNOUNCER_ACCOUNTS = "nightbot"

# 告知を見てから投稿するまでの間（秒）。この範囲でランダムに待つ
GIMMICK_DELAY_MIN = 5
GIMMICK_DELAY_MAX = 30

# 音声トリガーのギミック（v4.54）: 配信者の発言にトリガー語が含まれたら、
# 対応する単語を投稿する。書式: トリガー語=投稿単語 をカンマ区切りで複数可。空で無効
# 例: "ビクロイ=gg,勝った=gg"
SPEECH_GIMMICKS = "ビクロイ=gg"

# 同じ単語を再投稿するまでの最短間隔（秒）。誤認識・繰り返しで連発しないための保険
SPEECH_GIMMICK_COOLDOWN = 120

