"""Each Smackflix PC as a media player: what VLC plays, its controls, and the library to start something from."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from homeassistant.components.media_player import (
    BrowseError,
    BrowseMedia,
    MediaClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import SmackflixConfigEntry
from .entity import SmackflixEntity, add_for_each_device
from .hub import Device, SmackflixHub

SERIES_PREFIX = "series/"
MOVIE_PREFIX = "movie/"
SUPPORTED = (
    MediaPlayerEntityFeature.PLAY
    | MediaPlayerEntityFeature.PAUSE
    | MediaPlayerEntityFeature.STOP
    | MediaPlayerEntityFeature.SEEK
    | MediaPlayerEntityFeature.VOLUME_SET
    | MediaPlayerEntityFeature.NEXT_TRACK
    | MediaPlayerEntityFeature.PREVIOUS_TRACK
    | MediaPlayerEntityFeature.BROWSE_MEDIA
    | MediaPlayerEntityFeature.PLAY_MEDIA
    | MediaPlayerEntityFeature.TURN_OFF
)


async def async_setup_entry(hass: HomeAssistant, entry: SmackflixConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    hub = entry.runtime_data
    add_for_each_device(
        hass,
        hub,
        entry.entry_id,
        lambda device: [] if device.downloader else [SmackflixPlayer(hub, device)],
        async_add_entities,
        entry.async_on_unload,
    )


class SmackflixPlayer(SmackflixEntity, MediaPlayerEntity):
    _attr_name = None
    _attr_supported_features = SUPPORTED
    _attr_media_content_type = MediaType.VIDEO

    def __init__(self, hub: SmackflixHub, device: Device) -> None:
        super().__init__(hub, device)
        self._attr_unique_id = f"{device.agent_id}_player"

    @property
    def _state(self) -> dict[str, Any]:
        return self.device.remote_state

    @property
    def state(self) -> MediaPlayerState:
        state = self._state
        if not state.get("connected"):
            # VLC closed, or the PC asleep.
            return MediaPlayerState.OFF
        if state.get("playing"):
            return MediaPlayerState.PLAYING
        if state.get("state") == "paused":
            return MediaPlayerState.PAUSED
        return MediaPlayerState.IDLE

    @property
    def media_title(self) -> str | None:
        playing = self.device.now_playing
        if not self._state.get("connected") or not playing:
            return None
        if playing.get("episode"):
            return f"{playing.get('title', '')} S{playing.get('season', 1)} E{playing['episode']}".strip()
        return playing.get("title")

    @property
    def media_series_title(self) -> str | None:
        playing = self.device.now_playing
        return playing.get("title") if playing.get("episode") else None

    @property
    def media_season(self) -> str | None:
        season = self.device.now_playing.get("season")
        return str(season) if season else None

    @property
    def media_episode(self) -> str | None:
        episode = self.device.now_playing.get("episode")
        return str(episode) if episode else None

    @property
    def media_duration(self) -> int | None:
        return int(self._state.get("length_seconds") or 0) or None

    @property
    def media_position(self) -> int | None:
        return int(self._state.get("time_seconds") or 0) if self._state.get("connected") else None

    @property
    def media_position_updated_at(self) -> datetime | None:
        updated = self._state.get("updated_at_ms")
        return datetime.fromtimestamp(updated / 1000, tz=timezone.utc) if isinstance(updated, (int, float)) else None

    @property
    def volume_level(self) -> float | None:
        # Smackflix's 100% is VLC's normal volume; louder is left to the phone.
        volume = self._state.get("volume_percent")
        return min(1.0, volume / 100) if isinstance(volume, (int, float)) else None

    async def async_media_play(self) -> None:
        if self.state == MediaPlayerState.PAUSED:
            await self.hub.command(self.device.agent_id, "pause_toggle")

    async def async_media_pause(self) -> None:
        if self.state == MediaPlayerState.PLAYING:
            await self.hub.command(self.device.agent_id, "pause_toggle")

    async def async_media_stop(self) -> None:
        await self.hub.command(self.device.agent_id, "close_vlc")

    async def async_media_seek(self, position: float) -> None:
        length = self.media_duration
        if length:
            await self.hub.command(self.device.agent_id, "seek_to_percent", {"percent": round(position / length * 100, 2)})

    async def async_set_volume_level(self, volume: float) -> None:
        await self.hub.command(self.device.agent_id, "volume_set", {"value": round(volume * 100)})

    async def async_media_next_track(self) -> None:
        await self.hub.command(self.device.agent_id, "play", {"target": "next"})

    async def async_media_previous_track(self) -> None:
        await self.hub.command(self.device.agent_id, "play", {"target": "prev"})

    async def async_turn_off(self) -> None:
        await self.hub.command(self.device.agent_id, "sleep_pc")

    async def async_play_media(self, media_type: str, media_id: str, **kwargs: Any) -> None:
        """
        Starts a series where it was left (series/<id>), a movie (movie/<id>),
        or the last series (next, current or previous).
        """
        if media_id.startswith(SERIES_PREFIX):
            await self.hub.command(self.device.agent_id, "curr_episode", {"series_id": media_id[len(SERIES_PREFIX):]})
        elif media_id.startswith(MOVIE_PREFIX):
            await self.hub.command(self.device.agent_id, "play_movie", {"movie_id": media_id[len(MOVIE_PREFIX):]})
        elif media_id in ("next", "current", "previous"):
            await self.hub.command(self.device.agent_id, "play", {"target": media_id})
        else:
            raise HomeAssistantError(f"Unknown Smackflix media: {media_id}")

    async def async_browse_media(self, media_content_type: str | None = None, media_content_id: str | None = None) -> BrowseMedia:
        catalog = await self.hub.library(self.device.agent_id)

        def items(key: str, prefix: str, media_class: MediaClass) -> list[BrowseMedia]:
            return [
                BrowseMedia(
                    title=str(item.get("name", "")),
                    media_class=media_class,
                    media_content_type=MediaType.TVSHOW if prefix == SERIES_PREFIX else MediaType.MOVIE,
                    media_content_id=f"{prefix}{item['id']}",
                    can_play=True,
                    can_expand=False,
                    thumbnail=(
                        self.get_browse_image_url(MediaType.IMAGE, f"{prefix}{item['id']}", str(item["poster"]))
                        if item.get("poster")
                        else None
                    ),
                )
                for item in catalog.get(key) or []
                if isinstance(item, dict) and item.get("id")
            ]

        folders = {
            "series": BrowseMedia(
                title="Series",
                media_class=MediaClass.DIRECTORY,
                media_content_type="series",
                media_content_id="series",
                can_play=False,
                can_expand=True,
                children=items("tv_shows", SERIES_PREFIX, MediaClass.TV_SHOW),
                children_media_class=MediaClass.TV_SHOW,
            ),
            "movies": BrowseMedia(
                title="Movies",
                media_class=MediaClass.DIRECTORY,
                media_content_type="movies",
                media_content_id="movies",
                can_play=False,
                can_expand=True,
                children=items("movies", MOVIE_PREFIX, MediaClass.MOVIE),
                children_media_class=MediaClass.MOVIE,
            ),
        }
        if media_content_id in folders:
            return folders[media_content_id]
        if media_content_id:
            raise BrowseError(f"Unknown folder: {media_content_id}")
        return BrowseMedia(
            title=self.device.name,
            media_class=MediaClass.DIRECTORY,
            media_content_type="library",
            media_content_id="",
            can_play=False,
            can_expand=True,
            children=list(folders.values()),
            children_media_class=MediaClass.DIRECTORY,
        )

    async def async_get_browse_image(
        self, media_content_type: str, media_content_id: str, media_image_id: str | None = None
    ) -> tuple[bytes | None, str | None]:
        if not media_image_id:
            return None, None
        image = await self.hub.poster(self.device.agent_id, media_image_id)
        return image, "image/png" if image else None
