# Samsung Health, Health Connect, and Wear OS Step Sync Guide

## 1. Root Cause Analysis: The "Stale Sub-Page" Sync Issue

When testing step synchronization between a Galaxy Watch, Samsung Health (on an S26 Ultra), and Health Connect, leaving the phone idle with the Samsung Health app parked on the **Steps sub-page** results in stale step counts (`1,639` steps instead of `2,100` steps) until you manually navigate back to the **Home screen**.

### Why This Happens

This is an intentional architectural behavior in Samsung Health designed to conserve battery on both the watch and phone:

1. **Sync Triggers are Bound to the Home Screen:** Samsung Health only forces an immediate watch-to-phone Bluetooth sync—and a subsequent write to **Health Connect**—under three specific conditions:
   * When the Galaxy Watch initially reconnects via Bluetooth.
   * When the user **opens or resumes the Samsung Health Home screen**.
   * When the user manually pulls down to refresh on the Home screen.

2. **Stale Sub-Page Lifecycle:** Leaving the app open on the **Steps sub-page** holds onto the cached UI state (`1,639` steps) and never triggers the Home screen's `onResume()` sync handler.

3. **Passive Health Connect Architecture:** Health Connect is a passive local database. It only knows what Samsung Health explicitly pushes to it. Navigating back to the Samsung Health Home screen fires the sync trigger, pulls the `2,100` steps from the watch into Samsung Health's internal database, and flushes that update to Health Connect.

---

## 2. Device-Level & No-Code Workarounds

Because Health Connect cannot force Samsung Health to sync via external API calls, you can reduce background throttling on your phone using the following methods.

### A. Remove One UI Background Restrictions

Even when plugged into power via ADB, One UI throttles background sync workers for Samsung Health and its watch companion plugin unless they are explicitly set to unrestricted.

1. Open **Settings** > **Apps** on your S26 Ultra.
2. Search for and select **Samsung Health**.
3. Tap **Battery** and change the setting from *Optimized* to **Unrestricted**.
4. Go back to the **Apps** list, find your watch plugin (**Galaxy Watch Plugin** or **Galaxy Wearable**), and set its **Battery** usage to **Unrestricted** as well.
5. Open **Settings** > **Security and privacy** > **Privacy** > **Health Connect** > **App permissions** > **Samsung Health**, and verify **Allow background reads/sync** is enabled.
* **Verification:** Check ADB logcat for `HealthConnect` or `SHealth` sync workers firing periodically (typically every 15–30 minutes) without UI interaction.

### B. Bridge the Pipeline with Health Sync (No-Code Workaround)

To bypass Samsung Health's lazy Health Connect writes without changing your app's code, you can route data through **Health Sync** (by appyhapps), which polls Samsung Health's internal SDK on a stricter background schedule and writes the result directly into Health Connect.

1. Install **Health Sync** from the Play Store and configure **Samsung Health** as the base source and **Health Connect** as the destination for Steps.
2. Open **Health Connect** > **Data and access** > **Activity** > **Steps** > **Data sources and priority**.
3. Drag **Health Sync** to the top of the priority list above Samsung Health.
* **Verification:** Take a short walk with your watch while your phone sits idle; your app will receive updated Health Connect step frames within a few minutes without opening Samsung Health.

### C. Programmatic Sync Trigger via ADB (For Local Testing)

If you are running automated ADB logging scripts and want fresh data before your app polls Health Connect, have your script fire an intent to briefly wake the Samsung Health Home activity before reading:

```bash
adb shell am start -n com.sec.android.app.shealth/com.samsung.android.app.shealth.home.HomeMainActivity
```

---

## 3. Using the Samsung Health Data SDK (Sideloaded / No Partner Approval)

If you want to eliminate the 15–30 minute delay between **Samsung Health and Health Connect**, your app can query the **Samsung Health Data SDK** directly.

### Partner Approval Requirements

While the legacy (deprecated) `Samsung Health SDK for Android` required an access key from Samsung just to enable Developer Mode, the modern **Samsung Health Data SDK** splits Developer Mode into two tiers:

* **Reading Data (`AccessType.READ`):** Completely open in Developer Mode. **No partner approval, package registration, or access code is required.** Ideal for sideloaded apps and personal tools.
* **Writing Data (`AccessType.WRITE`) or Public Distribution:** Requires submitting a Partner Request to register your app's package name and SHA-256 signing certificate (and receive an access code).

### Step-by-Step: Enable Read-Only Access for a Sideloaded App

Normally, when an unregistered app queries the Samsung Health Data SDK, Samsung Health blocks it with error `2003: Permission not allowed due to SDK policy error` because your APK's SHA-256 signature is not on Samsung's server whitelist. Enabling Developer Mode bypasses this signature check locally on your device.

1. **Open About Samsung Health:**
   * Open the **Samsung Health** app on your phone, tap the **three-dot menu (⋮)** in the top-right corner, and navigate to **Settings** > **About Samsung Health**.
   * *Verification:* You will see the app version number displayed near the center of the screen.

2. **Unlock Developer Mode:**
   * Tap the **Version** number line rapidly **10 or more times** in a row.
   * *Verification:* A hidden **Developer mode (Samsung Health Data SDK)** button will appear below the version number.

3. **Enable Developer Mode for Data Read:**
   * Tap **Developer mode (Samsung Health Data SDK)**, accept the usage notice, and toggle **Developer Mode for Data Read** to **On** (leave the Client ID / Access Code section blank, as that is only for writing data).
   * *Verification:* The toggle stays active, and your sideloaded app can now call `HealthDataStore.requestPermissions()` for `DataTypes.STEPS` with `AccessType.READ` without throwing error `2003`.

### Important Caveats for Sideloaded Apps

* **Persistence:** This Developer Mode toggle stays active indefinitely across reboots and only resets if you uninstall or clear all app data for Samsung Health.
* **Android 15/16 Restricted Settings Block:** Because your APK is sideloaded via ADB or a file manager rather than installed from the Play Store, One UI may block sensitive health permission dialogs by default. If the permission prompt refuses to appear or displays *Restricted setting*, go to **Settings** > **Apps** > **\[Your Sideloaded App\]**, tap the **three-dot menu (⋮)** in the top right, and tap **Allow restricted settings**.
* **Watch-to-Phone Latency Still Applies:** Querying `DataTypes.STEPS` via the Samsung Health Data SDK eliminates the lag between Samsung Health and Health Connect, meaning your app immediately sees whatever Samsung Health knows. However, if your Galaxy Watch itself hasn't flushed its latest steps over Bluetooth to the Samsung Health phone app yet, you will still see the last synced watch total until the watch pushes a batch or Samsung Health's `HomeMainActivity` wakes up.

---

## 4. Wear OS Direct Architecture (Bypassing Samsung Health Entirely)

If relying on `Galaxy Watch -> Samsung Health -> Phone App` still introduces too much latency while your phone sits untouched, the most reliable architectural solution is to read the step sensor directly on the Galaxy Watch and transmit the frames to your phone app yourself.

### How the Direct Wear OS Pipeline Works

1. **Build a Companion Wear OS Module:**
   * Add a lightweight Wear OS module to your Android project using the exact same `applicationId` / package name and signing key as your phone app.

2. **Subscribe to Wear OS Health Services:**
   * Instead of relying on raw `SensorManager` step counters (which can get killed in the background or drift from system step counts), use **Health Services on Wear OS** (`androidx.health:health-services-client`).
   * Use `PassiveMonitoringClient` to register a `PassiveListenerService` or `PassiveListenerCallback` for `DataType.STEPS_DAILY` or `DataType.STEPS`.
   * Health Services batches hardware step tracking directly on the watch co-processor with minimal battery impact and delivers regular updates to your watch app in the background.

3. **Transmit Data via the Wearable Data Layer API:**
   * Whenever your watch's `PassiveListenerService` receives a new step count batch, push the payload to your phone using Google Play Services' **Wearable Data Layer API** (`com.google.android.gms:play-services-wearable`):
     * **`DataClient`:** Syncs a `DataMap` (e.g., path `/steps_sync`) that automatically reconciles state between the watch and phone whenever Bluetooth or Wi-Fi is connected.
     * **`MessageClient`:** Sends a lightweight, low-latency fire-and-forget RPC message directly to your phone app's `WearableListenerService`.

### Comparison of Approaches

| Architecture | Latency (Phone Idle) | Requires Partner Approval? | Complexity |
| ----- | ----- | ----- | ----- |
| **Health Connect Only** | 15 – 60+ minutes (or until Home screen opened) | No | Low |
| **Health Sync Bridge -> Health Connect** | ~5 – 15 minutes | No | Very Low (3rd-party app) |
| **Samsung Health Data SDK (`READ`)** | Instant from SHealth DB (still subject to Watch BT batching) | **No** (via Developer Mode) | Medium |
| **Wear OS Health Services + Data Layer** | Near Real-Time (Seconds) | **No** | High (Requires Watch APK) |

---

## 5. Code Implementation: Samsung Health Data SDK (Phone App)

### A. Gradle Setup (`app/build.gradle.kts`)

Download the **Samsung Health Data SDK** `.aar` file from the Samsung Developer portal and place it inside your phone module's `app/libs/` directory.

```kotlin
dependencies {
    // Load the local Samsung Health Data SDK AAR
    implementation(files("libs/samsung-health-data-api-1.0.0.aar"))
    
    // Coroutines for asynchronous queries
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.8.1")
}
```

### B. AndroidManifest.xml (Package Visibility)

Android 11+ requires declaring package visibility for Samsung Health so the SDK can bind to its internal service:

```xml
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="com.example.steptracker">

    <queries>
        <package android:name="com.sec.android.app.shealth" />
    </queries>

    <application ...>
        ...
    </application>
</manifest>
```

### C. Requesting Permissions and Querying Today's Total Steps

The Samsung Health Data SDK uses `DataType.StepsType.TOTAL` to aggregate deduplicated steps (combining phone and watch steps cleanly just like the Samsung Health Home card).

```kotlin
package com.example.steptracker

import android.app.Activity
import android.content.Context
import android.util.Log
import com.samsung.android.sdk.health.data.HealthDataService
import com.samsung.android.sdk.health.data.HealthDataStore
import com.samsung.android.sdk.health.data.permission.AccessType
import com.samsung.android.sdk.health.data.permission.Permission
import com.samsung.android.sdk.health.data.request.DataType
import com.samsung.android.sdk.health.data.request.DataTypes
import com.samsung.android.sdk.health.data.request.LocalTimeFilter
import java.time.LocalDate
import java.time.LocalDateTime

class SamsungHealthStepReader(private val context: Context) {

    private val store: HealthDataStore = HealthDataService.getStore(context)
    private val stepPermission = Permission.of(DataTypes.STEPS, AccessType.READ)

    /**
     * Checks if permission is granted; if not, launches the Samsung Health permission UI.
     */
    suspend fun ensurePermissions(activity: Activity): Boolean {
        val grantedPermissions = store.getGrantedPermissions(setOf(stepPermission))
        if (grantedPermissions.contains(stepPermission)) {
            return true
        }
        val result = store.requestPermissions(setOf(stepPermission), activity)
        return result.contains(stepPermission)
    }

    /**
     * Reads today's aggregated step count (Watch + Phone merged total) directly from Samsung Health.
     */
    suspend fun readTodayTotalSteps(): Long {
        val startOfDay: LocalDateTime = LocalDate.now().atStartOfDay()
        val now: LocalDateTime = LocalDateTime.now()

        val timeFilter = LocalTimeFilter.of(startOfDay, now)

        val request = DataType.StepsType.TOTAL.requestBuilder
            .setLocalTimeFilter(timeFilter)
            .build()

        val response = store.aggregateData(request)
        var totalSteps = 0L

        response.dataList.forEach { aggregatedData ->
            aggregatedData.value?.let { steps ->
                totalSteps += steps
            }
        }

        Log.d("SHealthReader", "Current Merged Steps in Samsung Health: $totalSteps")
        return totalSteps
    }
}
```

---

## 6. Code Implementation: Direct Wear OS Health Services + Data Layer

To completely bypass Samsung Health's sync intervals, create a **Wear OS module** (`:wear`) and a **Phone module** (`:app`) with the **exact same `applicationId` and signing key**.

### Part 1: Wear OS Watch Module (`:wear`)

#### A. Dependencies (`wear/build.gradle.kts`)

```kotlin
dependencies {
    // Wear OS Health Services for hardware-batched step tracking
    implementation("androidx.health:health-services-client:1.1.0-alpha05")
    
    // Wearable Data Layer API to push step frames to the phone
    implementation("com.google.android.gms:play-services-wearable:18.2.0")
    
    // Guava & Coroutines support for ListenableFuture
    implementation("com.google.guava:guava:32.1.3-android")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-guava:1.8.1")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-play-services:1.8.1")
}
```

#### B. Watch Manifest (`wear/src/main/AndroidManifest.xml`)

```xml
<manifest xmlns:android="http://schemas.android.com/apk/res/android">

    <!-- Required for reading step counts on Wear OS -->
    <uses-permission android:name="android.permission.ACTIVITY_RECOGNITION" />
    <uses-permission android:name="android.permission.BODY_SENSORS" />

    <application ...>
        <service
            android:name=".StepPassiveListenerService"
            android:exported="true"
            android:permission="com.google.android.wearable.healthservices.permission.PASSIVE_DATA_BINDING" />
    </application>
</manifest>
```

#### C. Registering Passive Step Monitoring on the Watch

Call `registerStepMonitoring()` once from your watch app's MainActivity after obtaining the `ACTIVITY_RECOGNITION` runtime permission:

```kotlin
package com.example.steptracker.wear

import android.content.Context
import android.util.Log
import androidx.health.services.client.HealthServices
import androidx.health.services.client.data.DataType
import androidx.health.services.client.data.PassiveListenerConfig
import kotlinx.coroutines.guava.await

suspend fun registerStepMonitoring(context: Context) {
    val healthClient = HealthServices.getClient(context)
    val passiveClient = healthClient.passiveMonitoringClient

    val config = PassiveListenerConfig.builder()
        .setDataTypes(setOf(DataType.STEPS_DAILY))
        .build()

    passiveClient.setPassiveListenerServiceAsync(
        StepPassiveListenerService::class.java,
        config
    ).await()

    Log.d("WearStepTracker", "Registered PassiveListenerService for STEPS_DAILY")
}
```

#### D. `PassiveListenerService` + Immediate Data Layer Sync

Whenever the watch hardware step counter updates `STEPS_DAILY`, this service wakes up in the background and immediately pushes the step count to your phone using `PutDataMapRequest.setUrgent()`.

```kotlin
package com.example.steptracker.wear

import android.util.Log
import androidx.health.services.client.PassiveListenerService
import androidx.health.services.client.data.DataPointContainer
import androidx.health.services.client.data.DataType
import com.google.android.gms.wearable.PutDataMapRequest
import com.google.android.gms.wearable.Wearable
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.tasks.await

class StepPassiveListenerService : PassiveListenerService() {

    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    override fun onNewDataPointsReceived(dataPoints: DataPointContainer) {
        val dailyStepsPoints = dataPoints.getData(DataType.STEPS_DAILY)
        val latestSteps = dailyStepsPoints.lastOrNull()?.value ?: return

        Log.d("WearStepTracker", "Watch recorded daily steps: $latestSteps")
        pushStepsToPhone(latestSteps)
    }

    private fun pushStepsToPhone(steps: Long) {
        serviceScope.launch {
            try {
                val dataClient = Wearable.getDataClient(this@StepPassiveListenerService)
                
                // Create a DataMap at path "/live_steps"
                val putDataReq = PutDataMapRequest.create("/live_steps").apply {
                    dataMap.putLong("steps_count", steps)
                    dataMap.putLong("timestamp", System.currentTimeMillis())
                }.asPutDataRequest().setUrgent() // .setUrgent() prevents batching delays!

                dataClient.putDataItem(putDataReq).await()
                Log.d("WearStepTracker", "Successfully pushed $steps steps to phone")
            } catch (e: Exception) {
                Log.e("WearStepTracker", "Failed to push steps to phone", e)
            }
        }
    }
}
```

---

### Part 2: Phone App Module (`:app`)

#### A. Phone Manifest (`app/src/main/AndroidManifest.xml`)

Register a `WearableListenerService` in your phone app so Android automatically wakes your phone app in the background the moment the watch pushes a `/live_steps` frame—even while the phone sits untouched on your bed.

```xml
<service
    android:name=".PhoneStepReceiverService"
    android:exported="true">
    <intent-filter>
        <action android:name="com.google.android.gms.wearable.DATA_CHANGED" />
        <data
            android:host="*"
            android:pathPrefix="/live_steps"
            android:scheme="wear" />
    </intent-filter>
</service>
```

#### B. Receiving the Step Frames on the Phone (`PhoneStepReceiverService.kt`)

```kotlin
package com.example.steptracker

import android.util.Log
import com.google.android.gms.wearable.DataEvent
import com.google.android.gms.wearable.DataEventBuffer
import com.google.android.gms.wearable.DataMapItem
import com.google.android.gms.wearable.WearableListenerService

class PhoneStepReceiverService : WearableListenerService() {

    override fun onDataChanged(dataEvents: DataEventBuffer) {
        for (event in dataEvents) {
            if (event.type == DataEvent.TYPE_CHANGED && event.dataItem.uri.path == "/live_steps") {
                val dataMap = DataMapItem.fromDataItem(event.dataItem).dataMap
                val steps = dataMap.getLong("steps_count")
                val timestamp = dataMap.getLong("timestamp")

                Log.d("PhoneStepReceiver", "Received live watch steps: $steps at $timestamp")
                // Update your local repository, database, or ADB log frame here!
            }
        }
    }
}
```