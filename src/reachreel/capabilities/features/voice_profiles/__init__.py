"""Voice profile feature plugin (list, show, create, delete)."""
from __future__ import annotations

from ...plugin import FeatureHost
from .modules import (
    VoiceProfileCreateModule,
    VoiceProfileDeleteModule,
    VoiceProfileListModule,
    VoiceProfileShowModule,
)
from .renderers import (
    render_voice_profile_create,
    render_voice_profile_delete,
    render_voice_profile_list,
    render_voice_profile_show,
)


class VoiceProfilesPlugin:
    id = "reachreel.voice_profiles"
    version = "1.0.0"

    def register(self, host: FeatureHost) -> None:
        host.register_module(
            "reel.voice_profile.list",
            VoiceProfileListModule(),
            renderer=render_voice_profile_list,
        )
        host.register_module(
            "reel.voice_profile.show",
            VoiceProfileShowModule(),
            renderer=render_voice_profile_show,
        )
        host.register_module(
            "reel.voice_profile.create",
            VoiceProfileCreateModule(),
            renderer=render_voice_profile_create,
        )
        host.register_module(
            "reel.voice_profile.delete",
            VoiceProfileDeleteModule(),
            renderer=render_voice_profile_delete,
        )


plugin = VoiceProfilesPlugin()
