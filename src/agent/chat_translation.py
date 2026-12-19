"""Bounded, opt-in cloud translation of game chat. Chat content stays in memory."""
from __future__ import annotations

from collections import OrderedDict, deque
from dataclasses import dataclass
import html
import logging
import re
import threading
import time
import unicodedata

import httpx
from .chat_phrases import EXTRA_PHRASES
from PySide6.QtCore import QThread, Signal
from .translation_services import PROVIDERS, PRIORITY, TranslationError, translate_text, translation_response

log = logging.getLogger(__name__)


def clean_chat(text: str) -> str:
    text = html.unescape(re.sub(r"</?color(?:=[^>]*)?>", "", text, flags=re.I))
    return "".join(c for c in text if unicodedata.category(c) != "Cf").strip()


def clean_translation_text(text: str) -> str:
    """Translation-only cleanup; the displayed ChatMessage stays untouched."""
    text = "".join(c for c in text if c in "\r\n\t" or unicodedata.category(c) != "Cc")
    return re.sub(r"[ \r\n\t]+", " ", text).strip()


def needs_translation(text: str) -> bool:
    text = re.sub(r"\[[a-z]\d{1,3}\]", "", text, flags=re.I)
    # Han-only and Chinese chat are already readable. Kana/Hangul distinguish
    # Japanese/Korean messages which may also contain Han characters.
    if re.search(r"[\u3040-\u30ff\uac00-\ud7af]", text):
        return True
    if re.search(r"[\u3400-\u9fff\U00020000-\U0003134f]", text):
        return False
    return any(c.isalpha() for c in text)


@dataclass(frozen=True)
class ChatMessage:
    id: int
    sender: str
    text: str
    channel: str
    enemy: bool = False


def parse_chat(records) -> list[ChatMessage]:
    result = []
    for record in records if isinstance(records, list) else []:
        if not isinstance(record, dict) or type(record.get("id")) is not int:
            continue
        text = clean_chat(str(record.get("msg") or ""))
        sender = clean_chat(str(record.get("sender") or ""))
        if text and sender:
            result.append(ChatMessage(record["id"], sender, text,
                                      clean_chat(str(record.get("mode") or "")), bool(record.get("enemy", False))))
    return result


TERMS = {"gg": "打得好／好局", "gl": "祝好运", "hf": "玩得开心", "gl hf": "祝好运，玩得开心",
         "nuke": "核弹", "tws": "边扫描边跟踪（TWS）", "cas": "近距空中支援（CAS）",
         "cap": "战斗空中巡逻（CAP）", "fox 1": "发射半主动雷达制导导弹（Fox 1）",
         "fox 2": "发射红外制导导弹（Fox 2）", "fox 3": "发射主动雷达制导导弹（Fox 3）"}

# 只匹配整句的常用战术短句；键在构建查表时统一规范化，避免子串误译。
PHRASES = {
    # Español
    "ayuda": "请求帮助", "necesito ayuda": "我需要帮助", "atención": "注意", "cuidado": "小心",
    "cúbreme": "掩护我", "retrocede": "后撤", "gracias": "谢谢", "lo siento": "对不起",
    "perdón": "抱歉", "avión enemigo": "敌机", "bien hecho": "干得好", "entiendo": "明白",
    "espera": "等等", "toma cobertura": "寻找掩护", "reagrupa": "集合", "fuego": "开火",
    # Deutsch
    "hilfe": "请求帮助", "ich brauche hilfe": "我需要帮助", "achtung": "注意", "vorsicht": "小心",
    "deck mich": "掩护我", "decke mich": "掩护我", "rückzug": "后撤", "zieh dich zurück": "后撤",
    "danke": "谢谢", "vielen dank": "非常感谢", "entschuldigung": "对不起", "tut mir leid": "很抱歉",
    "feindflugzeug": "敌机", "feindliche flugzeuge": "敌机", "gut gemacht": "干得好",
    "verstanden": "明白", "warte": "等等", "angriff": "进攻",
    # Français
    "aide": "请求帮助", "j'ai besoin d'aide": "我需要帮助", "attention": "注意",
    "fais attention": "小心", "couvre-moi": "掩护我", "replie-toi": "后撤", "merci": "谢谢",
    "désolé": "对不起", "avion ennemi": "敌机", "bien joué": "干得好", "compris": "明白",
    "attends": "等等", "à l'attaque": "进攻",
    # Português
    "ajuda": "请求帮助", "preciso de ajuda": "我需要帮助", "atenção": "注意",
    "tome cuidado": "小心", "cobre-me": "掩护我", "recuar": "后撤", "obrigado": "谢谢",
    "desculpa": "对不起", "desculpe": "对不起", "avião inimigo": "敌机", "bem feito": "干得好",
    "entendido": "明白", "obrigada": "谢谢", "ataque": "进攻",
    # Italiano
    "aiuto": "请求帮助", "ho bisogno di aiuto": "我需要帮助", "attenzione": "注意",
    "stai attento": "小心", "coprimi": "掩护我", "ritirati": "后撤", "grazie": "谢谢",
    "mi dispiace": "对不起", "scusa": "抱歉", "aereo nemico": "敌机", "ben fatto": "干得好",
    "capito": "明白", "aspetta": "等等", "attacca": "进攻",
    # Русский
    "помощь": "请求帮助", "нужна помощь": "需要帮助", "мне нужна помощь": "我需要帮助",
    "внимание": "注意", "осторожно": "小心", "прикрой меня": "掩护我", "отступаем": "后撤",
    "назад": "后撤", "спасибо": "谢谢", "извини": "对不起", "извините": "对不起",
    "вражеский самолёт": "敌机", "хорошо сделано": "干得好", "понял": "明白",
    "подожди": "等等", "в атаку": "进攻",
    # Polski
    "pomoc": "请求帮助", "potrzebuję pomocy": "我需要帮助", "uwaga": "注意", "ostrożnie": "小心",
    "osłoń mnie": "掩护我", "wycofaj się": "后撤", "dziękuję": "谢谢", "przepraszam": "对不起",
    "samolot wroga": "敌机", "wrogie samoloty": "敌机", "dobra robota": "干得好",
    "rozumiem": "明白", "czekaj": "等等", "do ataku": "进攻",
    # Türkçe
    "yardım": "请求帮助", "yardım edin": "请帮帮我", "yardıma ihtiyacım var": "我需要帮助",
    "dikkat": "注意", "dikkatli ol": "小心", "beni koru": "掩护我", "geri çekil": "后撤",
    "teşekkürler": "谢谢", "sağ ol": "谢谢", "özür dilerim": "对不起", "düşman uçağı": "敌机",
    "aferin": "干得好", "anladım": "明白", "bekle": "等等", "saldır": "进攻",
    # 日本語
    "助けて": "请求帮助", "助けが必要": "需要帮助", "気をつけて": "小心", "危ない": "危险",
    "援護して": "掩护我", "下がって": "后撤", "ありがとう": "谢谢", "ごめんなさい": "对不起",
    "敵機だ": "有敌机", "よくやった": "干得好", "わかった": "明白", "待って": "等等",
    "攻撃して": "进攻",
    # 한국어
    "도와주세요": "请求帮助", "도움이 필요해요": "需要帮助", "조심해": "小心", "주의": "注意",
    "엄호해": "掩护我", "후퇴해": "后撤", "감사합니다": "谢谢", "죄송합니다": "对不起",
    "적기": "敌机", "적기 발견": "发现敌机", "잘했어": "干得好", "알겠어": "明白",
    "잠깐만": "等等", "공격해": "进攻",
}

_HAN_RE = re.compile(r"[\u3400-\u9fff\U00020000-\U0003134f]")
_COORD_SUFFIX = re.compile(r"(?:\s*\[[a-z]\d{1,3}\])+\s*$", re.I)
_EDGE_PUNCT = " \t\r\n.?!,;:¿¡。！？，；：、…\"'“”‘’「」؟،"


def _normalize_phrase(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    # Turkish dotted/dotless i and Russian ё are folded for case-insensitive matching.
    text = text.replace("İ", "i").replace("ı", "i")
    text = text.lower().replace("ё", "е")
    text = re.sub(r"\s+", " ", text)
    return text.strip(_EDGE_PUNCT)


_LOCAL_PHRASES = {_normalize_phrase(key): value
                  for key, value in (EXTRA_PHRASES | PHRASES | TERMS).items()}


def _split_coords(text: str) -> tuple[str, str]:
    trimmed = text.rstrip(_EDGE_PUNCT)
    match = _COORD_SUFFIX.search(trimmed)
    if not match or not trimmed[:match.start()].strip():
        return text, ""
    return trimmed[:match.start()], match.group(0).strip()


def local_translation(text: str) -> str | None:
    """Match a whole known short phrase locally, preserving optional [f3] coordinates."""
    if not isinstance(text, str):
        return None
    body, coords = _split_coords(text)
    translated = _LOCAL_PHRASES.get(_normalize_phrase(body))
    if translated is None:
        return None
    return f"{translated} {coords}" if coords else translated


class ChatTranslator(QThread):
    translated = Signal(int, object, str)
    status_changed = Signal(int, str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._condition = threading.Condition()
        self._pending = deque(maxlen=8)
        self._generation = 0
        self._stopping = False
    @property
    def generation(self) -> int:
        with self._condition:
            return self._generation

    def reset(self) -> None:
        with self._condition:
            self._generation += 1
            self._pending.clear()
            self._condition.notify_all()

    def submit(self, message: ChatMessage) -> None:
        key = clean_translation_text(message.text)
        # Only exact local matches may bypass the Chinese chat filter.
        local = local_translation(key)
        if not local and not needs_translation(key):
            return
        with self._condition:
            self._pending.append((self._generation, time.monotonic(), message, key, local))
            self._condition.notify_all()

    def stop(self) -> None:
        with self._condition:
            self._stopping = True
            self._pending.clear()
            self._condition.notify_all()

    def run(self) -> None:
        threading.current_thread().name = "wt-translate"   # 日志里显示的线程名
        cache = OrderedDict()
        generation = -1
        available_after = {provider: 0.0 for provider in PRIORITY}
        next_request = {provider: 0.0 for provider in PRIORITY}
        client = None
        failing: set[str] = set()      # 已记过失败的服务，恢复时记一行
        try:
            while True:
                with self._condition:
                    while not self._pending and not self._stopping:
                        self._condition.wait()
                        if generation != self._generation:
                            cache.clear()
                            generation = self._generation
                    if self._stopping:
                        return
                    epoch, created, message, key, local = self._pending.popleft()
                if epoch != self.generation or time.monotonic() - created > 20:
                    continue
                if generation != epoch:
                    generation = epoch
                    cache.clear()
                if not key:
                    continue
                translated, selected = (local, "") if local else cache.get(key, (None, ""))
                if not translated:
                    for provider in PRIORITY:
                        now = time.monotonic()
                        if epoch != self.generation or now - created > 20:
                            break
                        if now < available_after[provider]:
                            continue
                        if len(key.encode("utf-8")) > (500 if provider == "mymemory" else 3000):
                            continue
                        with self._condition:
                            self._condition.wait_for(
                                lambda: self._stopping or epoch != self._generation,
                                timeout=max(0.0, next_request[provider] - now))
                            if self._stopping:
                                return
                        if epoch != self.generation or time.monotonic() - created > 20:
                            break
                        self.status_changed.emit(epoch, "正在翻译 · {0}", provider)
                        try:
                            if client is None:
                                client = httpx.Client(timeout=httpx.Timeout(4.0, connect=2.0),
                                                      headers={"User-Agent": "WTMonitorTerminal/9.9.9"})
                            next_request[provider] = time.monotonic() + (2.0 if provider == "deepl" else 1.0)
                            text, detected = translate_text(client, provider, key)
                            if detected.lower().startswith("zh"):
                                # The service identified a Chinese message missed by the local filter.
                                continue
                            candidate = clean_chat(text)
                            if not candidate:
                                raise TranslationError("翻译服务返回空内容")
                            # Untranslated echoes and non-Chinese output are not failures; try the next service.
                            if (_normalize_phrase(candidate) == _normalize_phrase(key)
                                    or not _HAN_RE.search(candidate)):
                                continue
                            translated = candidate
                            selected = provider
                            if provider in failing:
                                failing.discard(provider)
                                log.info("翻译服务恢复: %s", provider)
                            for term in ("tws", "cas", "fox 1", "fox 2", "fox 3"):
                                if re.search(r"\b" + re.escape(term) + r"\b", key, re.I):
                                    translated += " · " + TERMS[term]
                            cache[key] = (translated, selected)
                            if len(cache) > 128:
                                cache.popitem(last=False)
                            break
                        except (httpx.HTTPError, ValueError, TypeError, AttributeError, IndexError, KeyError,
                                TranslationError) as error:
                            limited = isinstance(error, TranslationError) or (
                                isinstance(error, httpx.HTTPStatusError) and error.response.status_code in (403, 429))
                            available_after[provider] = time.monotonic() + (300 if limited else 30)
                            failing.add(provider)
                            # 只记服务名/错误类型/状态码：异常文本和请求地址里带聊天原文，不能进日志
                            status = (error.response.status_code
                                      if isinstance(error, httpx.HTTPStatusError) else None)
                            if isinstance(error, TranslationError):
                                reason = str(error)        # 自定义提示，不含原文
                            elif isinstance(error, httpx.HTTPError):
                                reason = ""
                            else:
                                reason = "返回内容格式不对，接口可能已变"
                            log.warning("翻译失败: %s %s%s%s，暂停 %d 秒", provider, type(error).__name__,
                                        f" HTTP {status}" if status else "", f"（{reason}）" if reason else "",
                                        300 if limited else 30)
                    if not translated:
                        self.status_changed.emit(epoch, "翻译暂不可用，稍后自动恢复", "")
                        continue
                if epoch == self.generation and time.monotonic() - created <= 20:
                    self.translated.emit(epoch, message, translated)
                    status = "免费翻译已就绪 · {0}" if selected else "本地术语解释已就绪"
                    self.status_changed.emit(epoch, status, selected)
        finally:
            if client is not None:
                client.close()
