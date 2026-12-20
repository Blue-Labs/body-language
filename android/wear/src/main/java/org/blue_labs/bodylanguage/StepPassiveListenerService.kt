package org.blue_labs.bodylanguage

import android.Manifest
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.SystemClock
import android.provider.Settings
import android.util.Log
import java.time.Instant
import androidx.health.services.client.HealthServices
import androidx.health.services.client.PassiveListenerService
import androidx.health.services.client.data.DataPointContainer
import androidx.health.services.client.data.DataType
import androidx.health.services.client.data.PassiveListenerConfig
import com.google.android.gms.wearable.MessageEvent
import com.google.android.gms.wearable.PutDataMapRequest
import com.google.android.gms.wearable.Wearable
import com.google.android.gms.wearable.WearableListenerService
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.guava.await
import kotlinx.coroutines.launch
import kotlinx.coroutines.tasks.await

private const val TAG = "BodyLanguageWear"
const val PERM_READ_HEART_RATE = "android.permission.health.READ_HEART_RATE"
const val PERM_READ_BG = "android.permission.health.READ_HEALTH_DATA_IN_BACKGROUND"

fun hasStepsPermission(context: Context): Boolean =
    context.checkSelfPermission(Manifest.permission.ACTIVITY_RECOGNITION) == PackageManager.PERMISSION_GRANTED

fun hasHeartRatePermission(context: Context): Boolean =
    context.checkSelfPermission(PERM_READ_HEART_RATE) == PackageManager.PERMISSION_GRANTED ||
        context.checkSelfPermission(Manifest.permission.BODY_SENSORS) == PackageManager.PERMISSION_GRANTED

fun hasBackgroundPermission(context: Context): Boolean =
    context.checkSelfPermission(PERM_READ_BG) == PackageManager.PERMISSION_GRANTED ||
        (
            Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
                context.checkSelfPermission(Manifest.permission.BODY_SENSORS_BACKGROUND) == PackageManager.PERMISSION_GRANTED
            )

suspend fun publishWatchStatus(context: Context, active: List<String>) {
    try {
        val request = PutDataMapRequest.create("/watch_status").apply {
            dataMap.putBoolean("steps_granted", hasStepsPermission(context))
            dataMap.putBoolean("hr_granted", hasHeartRatePermission(context))
            dataMap.putBoolean("bg_granted", hasBackgroundPermission(context))
            dataMap.putString("active_streams", active.joinToString(", "))
            dataMap.putLong("updated_at", System.currentTimeMillis())
        }.asPutDataRequest().setUrgent()
        Wearable.getDataClient(context).putDataItem(request).await()
    } catch (error: Exception) {
        Log.w(TAG, "could not publish watch status to phone", error)
    }
}

suspend fun registerStepMonitoring(context: Context): List<String> {
    val types = mutableSetOf<DataType<*, *>>()
    if (hasStepsPermission(context)) {
        types += DataType.STEPS_DAILY
    }
    if (hasHeartRatePermission(context)) {
        types += DataType.HEART_RATE_BPM
    }
    if (types.isEmpty()) {
        publishWatchStatus(context, emptyList())
        return emptyList()
    }
    val passive = HealthServices.getClient(context).passiveMonitoringClient
    try {
        val config = PassiveListenerConfig.builder()
            .setDataTypes(types)
            .build()
        passive.setPassiveListenerServiceAsync(StepPassiveListenerService::class.java, config).await()
        passive.flushAsync().await()
        Log.i(TAG, "registered passive listener for ${types.map { it.name }}")
        val active = types.map { if (it == DataType.STEPS_DAILY) "steps" else "heart rate" }
        publishWatchStatus(context, active)
        return active
    } catch (error: Exception) {
        Log.w(TAG, "combined passive registration failed, falling back to steps only", error)
        if (DataType.STEPS_DAILY in types && types.size > 1) {
            val stepConfig = PassiveListenerConfig.builder()
                .setDataTypes(setOf(DataType.STEPS_DAILY))
                .build()
            passive.setPassiveListenerServiceAsync(StepPassiveListenerService::class.java, stepConfig).await()
            passive.flushAsync().await()
            Log.i(TAG, "registered fallback passive listener for STEPS_DAILY")
            val active = listOf("steps")
            publishWatchStatus(context, active)
            return active
        }
        publishWatchStatus(context, emptyList())
        throw error
    }
}

class WatchBootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val action = intent.action
        if (action != Intent.ACTION_BOOT_COMPLETED && action != Intent.ACTION_MY_PACKAGE_REPLACED) return
        val pending = goAsync()
        CoroutineScope(SupervisorJob() + Dispatchers.IO).launch {
            try {
                registerStepMonitoring(context.applicationContext)
            } catch (error: Exception) {
                Log.w(TAG, "boot/update passive listener registration failed", error)
            } finally {
                pending.finish()
            }
        }
    }
}

class WatchCommandListenerService : WearableListenerService() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    override fun onMessageReceived(messageEvent: MessageEvent) {
        if (messageEvent.path != "/watch_command") return
        val cmd = messageEvent.data.toString(Charsets.UTF_8)
        Log.i(TAG, "received watch command from phone: $cmd")
        scope.launch {
            try {
                registerStepMonitoring(applicationContext)
            } catch (error: Exception) {
                Log.w(TAG, "watch command listener registration failed", error)
            }
        }
        if (cmd == "open_permissions") {
            val settingsIntent = Intent(
                Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                Uri.fromParts("package", packageName, null),
            ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            runCatching { startActivity(settingsIntent) }.onFailure {
                val mainIntent = Intent(this, WearMainActivity::class.java)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                runCatching { startActivity(mainIntent) }
            }
        }
    }
}

class StepPassiveListenerService : PassiveListenerService() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    override fun onNewDataPointsReceived(dataPoints: DataPointContainer) {
        val boot = Instant.now().minusMillis(SystemClock.elapsedRealtime())
        val stepPoints = dataPoints.getData(DataType.STEPS_DAILY)
        if (stepPoints.isNotEmpty()) {
            // Each STEPS_DAILY point is the total since local midnight, through that point's end.
            val latest = stepPoints.maxBy { it.getEndInstant(boot) }
            val total = latest.value
            Log.i(
                TAG,
                "steps daily=$total points=${stepPoints.size} values=${stepPoints.joinToString { it.value.toString() }}",
            )
            if (total > 0L) {
                val recordedAt = latest.getEndInstant(boot).toEpochMilli()
                scope.launch {
                    try {
                        val request = PutDataMapRequest.create("/live_steps").apply {
                            dataMap.putLong("steps_count", total)
                            dataMap.putLong("timestamp", recordedAt)
                        }.asPutDataRequest().setUrgent()
                        Wearable.getDataClient(this@StepPassiveListenerService).putDataItem(request).await()
                    } catch (error: Exception) {
                        Log.w(TAG, "could not send steps to the phone", error)
                    }
                }
            }
        }

        val hrPoints = dataPoints.getData(DataType.HEART_RATE_BPM)
            .map { it.getTimeInstant(boot) to it.value.toInt() }
            .filter { (_, bpm) -> bpm in 25..240 }
            .sortedBy { it.first }
        if (hrPoints.isNotEmpty()) {
            val times = hrPoints.map { it.first.toEpochMilli() }.toLongArray()
            val bpms = hrPoints.map { it.second.toLong() }.toLongArray()
            Log.i(TAG, "heart rate points=${hrPoints.size} latest=${bpms.last()} bpm at ${hrPoints.last().first}")
            scope.launch {
                try {
                    val request = PutDataMapRequest.create(
                        "/live_heart_rate/${System.currentTimeMillis()}",
                    ).apply {
                        dataMap.putLongArray("timestamps", times)
                        dataMap.putLongArray("bpms", bpms)
                        dataMap.putLong("sent_at", System.currentTimeMillis())
                    }.asPutDataRequest().setUrgent()
                    Wearable.getDataClient(this@StepPassiveListenerService).putDataItem(request).await()
                } catch (error: Exception) {
                    Log.w(TAG, "could not send heart rate to the phone", error)
                }
            }
        }
    }
}
