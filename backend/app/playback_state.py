import random
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, List, Optional, Tuple


MAX_DEVICES = 100
DEVICE_TTL_SECONDS = 7 * 24 * 3600
MAX_PLAYED_HISTORY = 100
MAX_QUEUE_SIZE = 50


def _make_token(prefix: str, video_id: str) -> str:
    return f"{prefix}_{video_id}_{uuid.uuid4().hex[:8]}"


def _normalize_track(track: Dict) -> Dict:
    return {
        "id": track["id"],
        "title": track.get("title") or "Música",
        "channel": track.get("channel") or "YouTube",
        "thumbnail": track.get("thumbnail") or f"https://i.ytimg.com/vi/{track['id']}/hqdefault.jpg",
        "duration": track.get("duration"),
    }


@dataclass
class DevicePlaybackState:
    queue: List[Dict] = field(default_factory=list)
    current_index: int = 0
    current_token: Optional[str] = None
    enqueued_token: Optional[str] = None
    enqueued_index: Optional[int] = None
    offset_ms: int = 0
    loop_mode: str = "off"  # "off" | "one" | "all"
    shuffle: bool = False
    status: str = "IDLE"  # "IDLE" | "PLAYING" | "PAUSED" | "STOPPED"
    played_ids: Deque[str] = field(default_factory=lambda: deque(maxlen=MAX_PLAYED_HISTORY))
    played_titles: Deque[str] = field(default_factory=lambda: deque(maxlen=MAX_PLAYED_HISTORY))
    # Estado APL aislado por dispositivo
    apl_token: Optional[str] = None
    apl_is_loading: bool = False
    apl_pending_video_id: Optional[str] = None
    apl_pending_created_at: Optional[float] = None
    apl_started: bool = False
    apl_retried: bool = False
    media_retry_counts: Dict[str, int] = field(default_factory=dict)
    last_updated: float = field(default_factory=time.monotonic)


class PlaybackStateManager:
    """Gestiona colas de reproducción, offsets, modos y estado APL por dispositivo Alexa."""

    def __init__(self):
        self._lock = threading.RLock()
        self._devices: Dict[str, DevicePlaybackState] = {}

    def _get_state(self, device_id: str) -> DevicePlaybackState:
        key = device_id or "default"
        now = time.monotonic()
        if key not in self._devices:
            if len(self._devices) >= MAX_DEVICES:
                self._prune_stale(now)
            self._devices[key] = DevicePlaybackState(last_updated=now)
        state = self._devices[key]
        state.last_updated = now
        return state

    def _prune_stale(self, now: float) -> None:
        expired = [k for k, v in self._devices.items() if (now - v.last_updated) > DEVICE_TTL_SECONDS]
        for k in expired:
            del self._devices[k]
        if len(self._devices) >= MAX_DEVICES:
            oldest = sorted(self._devices.items(), key=lambda item: item[1].last_updated)
            for k, _ in oldest[: max(1, len(self._devices) - MAX_DEVICES + 1)]:
                del self._devices[k]

    def _record_played(self, state: DevicePlaybackState, track: Dict) -> None:
        if track["id"] not in state.played_ids:
            state.played_ids.append(track["id"])
        title = track.get("title")
        if title and title not in state.played_titles:
            state.played_titles.append(title)

    def start_queue(
        self,
        device_id: str,
        primary_track: Dict,
        suggestions: Optional[List[Dict]] = None,
    ) -> Tuple[Dict, str]:
        with self._lock:
            state = self._get_state(device_id)
            main_track = _normalize_track(primary_track)
            new_queue = [main_track]
            seen = {main_track["id"]}
            for item in suggestions or []:
                if isinstance(item, dict) and item.get("id") and item["id"] not in seen:
                    seen.add(item["id"])
                    new_queue.append(_normalize_track(item))
                    if len(new_queue) >= MAX_QUEUE_SIZE:
                        break

            state.queue = new_queue
            state.current_index = 0
            state.offset_ms = 0
            state.enqueued_token = None
            state.enqueued_index = None
            state.current_token = _make_token("ap", main_track["id"])
            state.status = "PLAYING"
            state.media_retry_counts.pop(main_track["id"], None)
            self._record_played(state, main_track)
            return dict(main_track), state.current_token

    def append_suggestions(self, device_id: str, tracks: Optional[List[Dict]]) -> int:
        if not tracks:
            return 0
        with self._lock:
            state = self._get_state(device_id)
            existing = {item["id"] for item in state.queue}
            added = 0
            for item in tracks:
                if len(state.queue) >= MAX_QUEUE_SIZE:
                    break
                if isinstance(item, dict) and item.get("id") and item["id"] not in existing:
                    state.queue.append(_normalize_track(item))
                    existing.add(item["id"])
                    added += 1
            return added

    def replace_upcoming(self, device_id: str, tracks: Optional[List[Dict]]) -> int:
        """Reemplaza las pistas futuras manteniendo intacta la pista actual e historial."""
        with self._lock:
            state = self._get_state(device_id)
            if not state.queue:
                return 0
            head = state.queue[: state.current_index + 1]
            existing = {item["id"] for item in head}
            new_tail = []
            for item in tracks or []:
                if len(head) + len(new_tail) >= MAX_QUEUE_SIZE:
                    break
                if isinstance(item, dict) and item.get("id") and item["id"] not in existing:
                    new_tail.append(_normalize_track(item))
                    existing.add(item["id"])
            state.queue = head + new_tail
            return len(new_tail)

    def get_played_ids(self, device_id: str) -> List[str]:
        with self._lock:
            return list(self._get_state(device_id).played_ids)

    def get_played_titles(self, device_id: str) -> List[str]:
        with self._lock:
            return list(self._get_state(device_id).played_titles)

    def get_current(self, device_id: str) -> Optional[Tuple[Dict, Optional[str], int]]:
        with self._lock:
            state = self._get_state(device_id)
            if not state.queue or not (0 <= state.current_index < len(state.queue)):
                return None
            return dict(state.queue[state.current_index]), state.current_token, state.offset_ms

    def get_upcoming(self, device_id: str, limit: int = 3) -> List[Dict]:
        with self._lock:
            state = self._get_state(device_id)
            if not state.queue:
                return []
            tail = [dict(item) for item in state.queue[state.current_index + 1 : state.current_index + 1 + limit]]
            if len(tail) < limit and state.loop_mode == "all":
                for item in state.queue[: state.current_index]:
                    if len(tail) >= limit:
                        break
                    tail.append(dict(item))
            return tail

    def needs_more_tracks(self, device_id: str, threshold: int = 3) -> bool:
        with self._lock:
            state = self._get_state(device_id)
            if not state.queue:
                return False
            remaining = len(state.queue) - 1 - state.current_index
            return remaining < threshold

    def _select_next_index(self, state: DevicePlaybackState) -> Optional[int]:
        if not state.queue:
            return None
        if state.loop_mode == "one":
            return state.current_index
        if state.shuffle and len(state.queue) > 1:
            played_set = set(state.played_ids)
            unplayed = [
                i for i, t in enumerate(state.queue)
                if i != state.current_index and t["id"] not in played_set
            ]
            pool = unplayed or [i for i in range(len(state.queue)) if i != state.current_index]
            return random.choice(pool)
        nxt = state.current_index + 1
        if nxt < len(state.queue):
            return nxt
        if state.loop_mode == "all":
            return 0
        return None

    def peek_next(self, device_id: str) -> Optional[Dict]:
        with self._lock:
            state = self._get_state(device_id)
            nxt = self._select_next_index(state)
            if nxt is None:
                return None
            return dict(state.queue[nxt])

    def select_track(
        self,
        device_id: str,
        *,
        video_id: Optional[str] = None,
        upcoming_index: Optional[int] = None,
        track_fallback: Optional[Dict] = None,
    ) -> Optional[Tuple[Dict, str]]:
        """Selecciona por ID o por índice (0-based relativo a próximas recomendaciones)."""
        with self._lock:
            state = self._get_state(device_id)
            target_idx = None

            if upcoming_index is not None and state.queue:
                candidate_idx = state.current_index + 1 + upcoming_index
                if 0 <= candidate_idx < len(state.queue):
                    target_idx = candidate_idx

            if target_idx is None and video_id:
                for i, item in enumerate(state.queue):
                    if item["id"] == video_id:
                        target_idx = i
                        break

            if target_idx is None and track_fallback and track_fallback.get("id"):
                normalized = _normalize_track(track_fallback)
                insert_at = min(len(state.queue), state.current_index + 1) if state.queue else 0
                state.queue.insert(insert_at, normalized)
                target_idx = insert_at

            if target_idx is None:
                return None

            state.current_index = target_idx
            state.offset_ms = 0
            state.enqueued_token = None
            state.enqueued_index = None
            track = dict(state.queue[target_idx])
            state.current_token = _make_token("ap", track["id"])
            state.status = "PLAYING"
            state.media_retry_counts.pop(track["id"], None)
            self._record_played(state, track)
            return track, state.current_token

    def prepare_enqueue_next(self, device_id: str, expected_token: Optional[str]) -> Optional[Tuple[Dict, str, str]]:
        with self._lock:
            state = self._get_state(device_id)
            if not state.queue or not state.current_token:
                return None
            if expected_token and expected_token != state.current_token:
                return None
            if state.enqueued_token:
                return None
            nxt = self._select_next_index(state)
            if nxt is None:
                return None
            next_track = dict(state.queue[nxt])
            next_token = _make_token("ap", next_track["id"])
            state.enqueued_token = next_token
            state.enqueued_index = nxt
            return next_track, next_token, state.current_token

    def advance_next(self, device_id: str) -> Optional[Tuple[Dict, str]]:
        with self._lock:
            state = self._get_state(device_id)
            nxt = self._select_next_index(state)
            if nxt is None:
                return None
            state.current_index = nxt
            state.offset_ms = 0
            state.enqueued_token = None
            state.enqueued_index = None
            track = dict(state.queue[nxt])
            state.current_token = _make_token("ap", track["id"])
            state.status = "PLAYING"
            state.media_retry_counts.pop(track["id"], None)
            self._record_played(state, track)
            return track, state.current_token

    def step_previous(
        self,
        device_id: str,
        observed_offset_ms: Optional[int] = None,
    ) -> Optional[Tuple[Dict, str]]:
        with self._lock:
            state = self._get_state(device_id)
            if not state.queue:
                return None
            effective_offset = observed_offset_ms if observed_offset_ms is not None else state.offset_ms
            if effective_offset <= 10000 and state.current_index > 0:
                state.current_index -= 1
            state.offset_ms = 0
            state.enqueued_token = None
            state.enqueued_index = None
            track = dict(state.queue[state.current_index])
            state.current_token = _make_token("ap", track["id"])
            state.status = "PLAYING"
            state.media_retry_counts.pop(track["id"], None)
            return track, state.current_token

    def restart_current(self, device_id: str) -> Optional[Tuple[Dict, str]]:
        with self._lock:
            state = self._get_state(device_id)
            if not state.queue or not (0 <= state.current_index < len(state.queue)):
                return None
            state.offset_ms = 0
            state.enqueued_token = None
            state.enqueued_index = None
            track = dict(state.queue[state.current_index])
            state.current_token = _make_token("ap", track["id"])
            state.status = "PLAYING"
            return track, state.current_token

    def resume_current(self, device_id: str) -> Optional[Tuple[Dict, str, int]]:
        with self._lock:
            state = self._get_state(device_id)
            if not state.queue or not (0 <= state.current_index < len(state.queue)):
                return None
            track = dict(state.queue[state.current_index])
            if not state.current_token:
                state.current_token = _make_token("ap", track["id"])
            state.enqueued_token = None
            state.enqueued_index = None
            state.status = "PLAYING"
            return track, state.current_token, state.offset_ms

    def record_started(self, device_id: str, token: Optional[str]) -> Optional[Dict]:
        with self._lock:
            state = self._get_state(device_id)
            if token and state.current_token and token not in (state.current_token, state.enqueued_token):
                return None
            if token and token == state.enqueued_token and state.enqueued_index is not None:
                if 0 <= state.enqueued_index < len(state.queue):
                    state.current_index = state.enqueued_index
                    track = state.queue[state.current_index]
                    self._record_played(state, track)
                state.current_token = token
                state.enqueued_token = None
                state.enqueued_index = None
                state.offset_ms = 0
            state.status = "PLAYING"
            if state.queue and 0 <= state.current_index < len(state.queue):
                return dict(state.queue[state.current_index])
            return None

    def record_stopped(self, device_id: str, token: Optional[str], offset_ms: Optional[int]) -> None:
        with self._lock:
            state = self._get_state(device_id)
            if token and state.current_token and token != state.current_token:
                return
            if offset_ms is not None:
                state.offset_ms = max(0, int(offset_ms))
            state.status = "PAUSED"

    def record_finished(self, device_id: str, token: Optional[str]) -> None:
        with self._lock:
            state = self._get_state(device_id)
            if token and state.current_token and token != state.current_token:
                return
            state.offset_ms = 0
            if not state.enqueued_token:
                state.status = "STOPPED"

    def set_offset(self, device_id: str, offset_ms: Optional[int]) -> None:
        if offset_ms is None:
            return
        with self._lock:
            self._get_state(device_id).offset_ms = max(0, int(offset_ms))

    def set_loop_mode(self, device_id: str, mode: str) -> str:
        with self._lock:
            state = self._get_state(device_id)
            state.loop_mode = mode if mode in ("off", "one", "all") else "off"
            return state.loop_mode

    def set_shuffle(self, device_id: str, enabled: bool) -> bool:
        with self._lock:
            state = self._get_state(device_id)
            state.shuffle = bool(enabled)
            return state.shuffle

    # --- Ciclo de vida APL por dispositivo ---
    def register_apl_document(
        self,
        device_id: str,
        video_id: str,
        *,
        is_loading: bool,
    ) -> str:
        with self._lock:
            state = self._get_state(device_id)
            token = _make_token("mv", video_id)
            state.apl_token = token
            state.apl_is_loading = is_loading
            state.apl_pending_video_id = video_id if is_loading else None
            state.apl_pending_created_at = time.monotonic() if is_loading else None
            state.apl_started = False
            state.apl_retried = False
            return token

    def get_active_apl_token(self, device_id: str) -> Optional[str]:
        with self._lock:
            return self._get_state(device_id).apl_token

    def has_active_apl_video(self, device_id: str, context_token: Optional[str] = None) -> bool:
        with self._lock:
            state = self._get_state(device_id)
            if not state.apl_token or state.apl_is_loading:
                return False
            if context_token and context_token != state.apl_token:
                return False
            return True

    def clear_apl_document(self, device_id: str) -> None:
        with self._lock:
            state = self._get_state(device_id)
            state.apl_token = None
            state.apl_is_loading = False
            state.apl_pending_video_id = None
            state.apl_pending_created_at = None
            state.apl_started = False
            state.apl_retried = False

    def can_update_apl_in_place(self, device_id: str, context_token: Optional[str]) -> Optional[str]:
        with self._lock:
            state = self._get_state(device_id)
            if not context_token or not state.apl_token or state.apl_is_loading:
                return None
            if context_token != state.apl_token:
                return None
            return state.apl_token

    def get_pending_loading(self, device_id: str, token: Optional[str], video_id: Optional[str]) -> Optional[float]:
        with self._lock:
            state = self._get_state(device_id)
            if not state.apl_is_loading or state.apl_token != token:
                return None
            if state.apl_pending_video_id != video_id:
                return None
            return state.apl_pending_created_at

    def mark_apl_started(self, device_id: str, token: Optional[str]) -> None:
        with self._lock:
            state = self._get_state(device_id)
            if token and token == state.apl_token:
                state.apl_started = True

    def claim_apl_start_retry(self, device_id: str, token: Optional[str]) -> str:
        with self._lock:
            state = self._get_state(device_id)
            if not token or token != state.apl_token:
                return "obsolete"
            if state.apl_started:
                return "already_started"
            if state.apl_retried:
                return "already_retried"
            state.apl_retried = True
            return "retry"

    def increment_media_retry(self, device_id: str, video_id: str) -> int:
        with self._lock:
            state = self._get_state(device_id)
            count = state.media_retry_counts.get(video_id, 0) + 1
            state.media_retry_counts[video_id] = count
            return count
