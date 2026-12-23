# Samsung Health sleep oxygen on Android

The standard Body Language build uses Health Connect for oxygen readings. For a local
Samsung phone build that also imports detailed sleep oxygen, download the Samsung
Health Data SDK 1.1.0 from Samsung and extract its AAR outside the repository. Build
from `android/` using Android 10 or later on the phone:

```sh
./gradlew :app:assembleDebug -PsamsungHealthDataSdk=/absolute/path/to/samsung-health-data-api-1.1.0.aar
```

In Samsung Health, enable **Samsung Health Data SDK** developer mode for local testing.
In Body Language, choose **Import Samsung sleep oxygen** and allow **Blood oxygen**
read access. The button reads the last seven days. Samsung sync runs separately from
Health Connect, so it does not depend on Health Connect permissions. DataViewer
is not required.

On servers with migration `0016_samsung_oxygen_changes`, the phone saves a checkpoint
after a successful sync and sends new records, corrections, and deletions by Samsung
record ID. A reimport links legacy intervals with matching timestamps to their Samsung
record IDs. Unmatched older intervals imported without an ID cannot be reconciled by
ID. Older servers still receive recent interval values, but do not apply deletions.

The SpO₂ chart shows Samsung's interval value and min–max, with gaps left blank.
Health Connect spot readings remain on the same chart. This import does not start new
measurements, add automatic daytime monitoring, or request Sleep access. A public
build using the Samsung SDK must be registered with Samsung under its distribution
signing certificate; keep the AAR out of source control.
