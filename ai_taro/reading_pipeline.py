"""
読み上げパイプライン v4.57（§2 改造Aの統合部）

これまでの部品（読み上げ辞書・除外リスト・VOICEVOX・Gemini TTS）を1本につなぐ。
視聴者コメント1件を受け取り、読むべきかどうかを判定し、辞書を通し、
言語を判定し、日本語ならVOICEVOX、外国語ならGemini TTSで音声化する。
英語は従来どおりVOICEVOXで代読できるが、中国語は合成に失敗したら読み飛ばす。

【まだやっていないこと（配信後の統合作業）】
- gui_app.pyへの配線（Twitchのコメント受信→ここを呼ぶ→実際に再生）
- 名前を読むかどうかの制御（TTAの設定=オフに合わせる。§7で確認済みだがここには未反映）
- 太郎の発言との再生キュー統合（§3）
"""

import logging
import re
import unicodedata

import reading_dictionary
import reading_exclusions
import voicevox_client
import gemini_tts_client

logger = logging.getLogger(__name__)

_KANA_RE = re.compile(r"[ぁ-ゖァ-ヺ]")
_HAN_RE = re.compile(r"[㐀-䶿一-鿿]")
# 日本語に出にくい字・言い回しだけを手掛かりにする。共通する漢字だけなら従来の日本語扱い。
_CHINESE_CUE_RE = re.compile(
    r"[你们吗嗎这這麼么没对给说让过枪厉输谢请欢歡还]"
    r"|我們|謝謝|那一槍|好厲害|太[^，。！？!?]{1,8}了"
)


def detect_language(text: str) -> str:
    """かなを優先し、中国語に特徴的な字や表現があれば中国語として読む。"""
    normalized = unicodedata.normalize("NFKC", text or "")
    if _KANA_RE.search(normalized):
        return "ja"
    if _CHINESE_CUE_RE.search(normalized):
        return "zh"
    if _HAN_RE.search(normalized):
        return "ja"
    return "en"


def strip_emotes(text: str, emote_names, keep_words=()) -> str:
    """
    Twitchエモートの名前を取り除く（TTAの「エモートを読む＝オフ」に合わせる）。
    ただし読み上げ辞書に登録された語（チャンネル絵文字 higereGg→GG 等）は残し、辞書で読ませる。
    """
    if not emote_names:
        return text
    drop = set(emote_names) - set(keep_words)
    kept = [tok for tok in text.split() if tok not in drop]
    return " ".join(kept)


def truncate_japanese(text: str, max_chars: int) -> str:
    """棒読みちゃんの今の設定（30文字を超えたら「以下略」）に合わせる。0以下なら切らない。"""
    if max_chars and max_chars > 0 and len(text) > max_chars:
        return text[:max_chars] + "、以下略"
    return text


def read_comment(username: str, text: str, gemini_api_key: str,
                  dictionary_data: dict = None, exclusions_data: dict = None,
                  voicevox_synthesize=voicevox_client.synthesize,
                  gemini_synthesize=gemini_tts_client.synthesize,
                  emote_names=None, max_chars_ja: int = 0):
    """
    視聴者コメント1件を読み上げ音声(WAVバイト列)にする。
    読まない判定・合成失敗のときは None。

    voicevox_synthesize / gemini_synthesize は差し替え可能（テスト用）。
    dictionary_data / exclusions_data を省略すると、その場でファイルから読み込む
    （呼び出しのたびに読み込むと非効率なので、実配線時は呼び出し側でキャッシュして渡すこと）。
    emote_names: そのコメントに含まれるTwitchエモート名（読まずに取り除く）
    max_chars_ja: 日本語をこの文字数で切って「以下略」（0なら切らない）
    """
    if exclusions_data is None:
        exclusions_data = reading_exclusions.load_exclusions()
    if not reading_exclusions.should_read(username, exclusions_data):
        return None

    if dictionary_data is None:
        dictionary_data = reading_dictionary.load_dictionary()
    text = strip_emotes(text or "", emote_names, keep_words=dictionary_data.get("words", {}).keys())
    reading_text = reading_dictionary.apply_reading(text, dictionary_data)
    if not reading_text or not reading_text.strip():
        return None

    # 辞書でかなを加える前の原文で中国語を判定する。
    if detect_language(text) == "zh":
        audio = gemini_synthesize(text, api_key=gemini_api_key,
                                  style="Read the original text aloud in Mandarin Chinese.")
        if audio is None:
            logger.warning("Gemini TTSで中国語を読み上げられなかったため、今回は読み飛ばします")
        return audio

    if detect_language(reading_text) == "ja":
        return voicevox_synthesize(truncate_japanese(reading_text, max_chars_ja))

    # 英語: Gemini TTSが基本。落ちたらVOICEVOXへフォールバック（✅決定事項）
    audio = gemini_synthesize(reading_text, api_key=gemini_api_key)
    if audio is not None:
        return audio
    logger.warning("Gemini TTSが使えないため、英語コメントもVOICEVOXで読みます")
    return voicevox_synthesize(reading_text)
