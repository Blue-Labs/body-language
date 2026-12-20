package org.blue_labs.bodylanguage

import android.util.Log
import com.google.android.gms.wearable.DataEvent
import com.google.android.gms.wearable.DataEventBuffer
import com.google.android.gms.wearable.DataMapItem
import com.google.android.gms.wearable.Wearable
import com.google.android.gms.wearable.WearableListenerService
import java.time.Instant
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.tasks.await

internal class WatchStepReceiverService : WearableListenerService() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    override fun onDataChanged(dataEvents: DataEventBuffer) {
        for (event in dataEvents) {
            if (event.type != DataEvent.TYPE_CHANGED) continue
            val path = event.dataItem.uri.path
            val itemUri = event.dataItem.uri
            val data = DataMapItem.fromDataItem(event.dataItem).dataMap
            if (path == LIVE_STEPS) {
                if (!data.containsKey("steps_count")) continue
                val steps = data.getLong("steps_count")
                val recordedAt = Instant.ofEpochMilli(data.getLong("timestamp"))
                Log.i(HealthSync.TAG, "watch daily steps $steps at $recordedAt")
                scope.launch {
                    try {
                        HealthSync(applicationContext).ingestWatchDailySteps(steps, recordedAt)
                    } catch (error: Exception) {
                        Log.w(HealthSync.TAG, "watch steps were not stored", error)
                    }
                }
            } else if (path == LIVE_HEART_RATE || (path != null && path.startsWith("$LIVE_HEART_RATE/"))) {
                val timestamps = data.getLongArray("timestamps") ?: continue
                val bpms = data.getLongArray("bpms") ?: continue
                val count = minOf(timestamps.size, bpms.size)
                if (count <= 0) continue
                val samples = (0 until count).map { idx ->
                    Instant.ofEpochMilli(timestamps[idx]) to bpms[idx].toInt()
                }
                val latest = samples.last()
                GatewayStore.setWatchHeartRate(applicationContext, latest.second, latest.first)
                Log.i(HealthSync.TAG, "watch heart rate batch=${samples.size} latest=${latest.second} bpm")
                scope.launch {
                    try {
                        HealthSync(applicationContext).ingestWatchHeartRate(samples)
                    } catch (error: Exception) {
                        Log.w(HealthSync.TAG, "watch heart rate was not stored", error)
                    }
                    if (path != LIVE_HEART_RATE) {
                        try {
                            Wearable.getDataClient(applicationContext).deleteDataItems(itemUri).await()
                        } catch (error: Exception) {
                            Log.w(HealthSync.TAG, "watch heart rate item was not deleted", error)
                        }
                    }
                }
            } else if (path == WATCH_STATUS) {
                val stepsGranted = data.getBoolean("steps_granted", false)
                val hrGranted = data.getBoolean("hr_granted", false)
                val bgGranted = data.getBoolean("bg_granted", false)
                val activeStreams = data.getString("active_streams", "") ?: ""
                val updatedAt = Instant.ofEpochMilli(
                    data.getLong("updated_at", System.currentTimeMillis()),
                )
                GatewayStore.setWatchPermStatus(
                    applicationContext,
                    stepsGranted = stepsGranted,
                    hrGranted = hrGranted,
                    bgGranted = bgGranted,
                    activeStreams = activeStreams,
                    updatedAt = updatedAt,
                )
                Log.i(
                    HealthSync.TAG,
                    "watch status steps=$stepsGranted hr=$hrGranted bg=$bgGranted active=$activeStreams",
                )
            }
        }
    }

    companion object {
        const val LIVE_STEPS: String = "/live_steps"
        const val LIVE_HEART_RATE: String = "/live_heart_rate"
        const val WATCH_STATUS: String = "/watch_status"
    }
}
