# Prepared secure Voice credential release

Gabbee `0.1.0_p20261002-r6` pins accepted provider source
`b4462610de605490336b0c1e702f15b7a45f4b4b`. It supplies the optional same-owner
VoiceConfiguration1 extension used by QindaQt Settings for masked key entry,
secure saved-key reload and configured/effective fallback truth. Voice1 remains
unchanged; native secure storage and engine state stay provider-owned.

The new overlay recipe and this repository's packaging mirror are byte-identical
copies of immutable r5 with only the source pin and dependency declarations
changed. The direct Jeepney use requires `>=dev-python/jeepney-0.9`; the explicit
`>=dev-python/secretstorage-3.3` floor matches the pre-existing Python project
requirement. Keep Python single-implementation selection, qindaqt/Whisper
constraint, headless activation, IBus, watchdog and unit installation contracts.
All old recipes are retained. This git-r3 package has no archive distfile or
Manifest row to fabricate.

The source pair has independent review and passed 98 focused provider tests plus
two subtests, along with actual disposable-bus Python/C++ reload and save using
synthetic credentials. Recipe/source review, a separately leased private signed
Portage buildpkgonly, full image ledger and actual image-code private-bus import
and interoperability gates precede artifact review. Product installation,
provider restart, native user unlock and real microphone/API use remain manager
adoption gates. No release delivery metadata changes are part of this recipe.
