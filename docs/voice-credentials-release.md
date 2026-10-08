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

## Private signed artifact evidence

The reviewed recipe was built with Portage buildpkgonly under one CPU and 1GiB,
with private output/cache paths. Settings, exact one-package pretend and build
exited zero; the build took36.79s. The private r6-1 GPkg is1,003,520 bytes with
SHA256 `25fc928ae5643cefb5c6adfd42feab4cc6492e4ff272650a3351b79d4633967f`.
Full required Portage signature verification and direct GPG VALIDSIG matched
primary `D1D453A84F0C34DCE86E5B23A8EDE14F4FDA54D2`.

The extracted-image ledger contains269 files, one symlink and35 directories.
All60 installed Gabbee Python sources match accepted source b446261 exactly.
Recipe, dependencies, activation, IBus, watchdog and recovery units passed their
image checks. Image-only imports, disposable-bus save/reload and the actual C++
client roundtrip passed (three Qt checks, zero failures/skips). The image ledger
remained unchanged. World, profile and normal Gabbee package-store snapshots
were unchanged; no installation or provider restart was performed.

The eclass used the private DISTDIR/git3-src cache and warned that EGIT_STORE_DIR
is obsolete; subsequent build plans should set EGIT3_STORE_DIR explicitly. The
temporary detailed build log was cleaned before retention; the top-level build
log, exact command/result records and signed artifact evidence are preserved.
Artifact review and manager adoption remain separate gates.
