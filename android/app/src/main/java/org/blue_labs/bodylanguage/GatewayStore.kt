package org.blue_labs.bodylanguage

import android.content.Context
import java.security.MessageDigest
import java.time.Instant

internal object GatewayStore {
    const val DEFAULT_SERVER = "https://bodylanguage.blue-labs.org"
    const val SOURCE = "health_connect"

    private const val FILE = "bodylanguage"
    private const val SERVER = "server_base"
    private const val INGEST_TOKEN = "ingest_token"

    private fun prefs(context: Context) =
        context.getSharedPreferences(FILE, Context.MODE_PRIVATE)

    fun serverBase(context: Context): String =
        prefs(context).getString(SERVER, DEFAULT_SERVER) ?: DEFAULT_SERVER

    fun ingestToken(context: Context): String =
        prefs(context).getString(INGEST_TOKEN, "") ?: ""

    fun setSyncDestination(context: Context, base: String, token: String) {
        prefs(context).edit().putString(SERVER, base.trim().trimEnd('/'))
            .putString(INGEST_TOKEN, token.trim()).apply()
    }

    fun syncDestination(context: Context): SyncDestination {
        val settings = prefs(context).all
        return SyncDestination(settings[SERVER] as? String ?: DEFAULT_SERVER, settings[INGEST_TOKEN] as? String ?: "")
    }

    private fun samsungCheckpointKey(destination: SyncDestination): String {
        val scope = MessageDigest.getInstance("SHA-256")
            .digest("${destination.base}\n${destination.token}".toByteArray())
            .joinToString("") { "%02x".format(it) }
        return "samsung_oxygen_checkpoint_$scope"
    }

    fun samsungOxygenCheckpoint(context: Context, destination: SyncDestination): Instant? =
        prefs(context).getLong(samsungCheckpointKey(destination), 0L)
            .takeIf { it > 0L }?.let(Instant::ofEpochMilli)

    fun setSamsungOxygenCheckpoint(context: Context, destination: SyncDestination, time: Instant) {
        prefs(context).edit().putLong(samsungCheckpointKey(destination), time.toEpochMilli()).apply()
    }

    fun cursor(context: Context, metric: String): Instant {
        val millis = prefs(context).getLong("cursor_$metric", 0L)
        return if (millis <= 0L) Instant.EPOCH else Instant.ofEpochMilli(millis)
    }

    fun setCursor(context: Context, metric: String, at: Instant) {
        prefs(context).edit().putLong("cursor_$metric", at.toEpochMilli()).apply()
    }

    @Synchronized
    fun watchDailySteps(context: Context): Pair<Long, Instant>? {
        val steps = prefs(context).getLong(WATCH_STEPS, -1L)
        val millis = prefs(context).getLong(WATCH_STEPS_AT, 0L)
        if (steps < 0L || millis <= 0L) return null
        return steps to Instant.ofEpochMilli(millis)
    }

    @Synchronized
    fun setWatchDailySteps(context: Context, steps: Long, at: Instant): Boolean {
        val current = watchDailySteps(context)
        if (current != null && at < current.second) return false
        prefs(context).edit()
            .putLong(WATCH_STEPS, steps)
            .putLong(WATCH_STEPS_AT, at.toEpochMilli())
            .apply()
        return true
    }

    fun watchStepDelta(context: Context): Pair<Long, Instant>? {
        val steps = prefs(context).getLong(WATCH_DELTA, 0L)
        val millis = prefs(context).getLong(WATCH_DELTA_AT, 0L)
        if (steps <= 0L || millis <= 0L) return null
        return steps to Instant.ofEpochMilli(millis)
    }

    fun setWatchStepDelta(context: Context, steps: Long, at: Instant) {
        prefs(context).edit()
            .putLong(WATCH_DELTA, steps)
            .putLong(WATCH_DELTA_AT, at.toEpochMilli())
            .apply()
    }

    fun stepBaseline(context: Context): Long? {
        val value = prefs(context).getLong(STEP_BASELINE, -1L)
        return if (value < 0L) null else value
    }

    fun setStepBaseline(context: Context, steps: Long) {
        prefs(context).edit().putLong(STEP_BASELINE, steps).apply()
    }

    fun historyRunning(context: Context): Boolean =
        prefs(context).getBoolean(HISTORY_RUNNING, false)

    fun setHistoryRunning(context: Context, running: Boolean) {
        prefs(context).edit().putBoolean(HISTORY_RUNNING, running).apply()
    }

    fun historyCursor(context: Context, metric: String): Instant? {
        val millis = prefs(context).getLong("history_$metric", 0L)
        return if (millis <= 0L) null else Instant.ofEpochMilli(millis)
    }

    fun setHistoryCursor(context: Context, metric: String, at: Instant) {
        prefs(context).edit().putLong("history_$metric", at.toEpochMilli()).apply()
    }

    fun clearHistoryCursors(context: Context) {
        val edit = prefs(context).edit()
        for (metric in HISTORY_METRICS) {
            edit.remove("history_$metric")
        }
        edit.apply()
    }

    fun flag(context: Context, name: String): Boolean =
        prefs(context).getBoolean(name, false)

    fun setFlag(context: Context, name: String, value: Boolean) {
        prefs(context).edit().putBoolean(name, value).apply()
    }

    fun setWatchHeartRate(context: Context, bpm: Int, at: Instant) {
        prefs(context).edit()
            .putInt(WATCH_BPM, bpm)
            .putLong(WATCH_BPM_AT, at.toEpochMilli())
            .apply()
    }

    fun watchHeartRate(context: Context): Pair<Int, Instant>? {
        val bpm = prefs(context).getInt(WATCH_BPM, -1)
        val millis = prefs(context).getLong(WATCH_BPM_AT, 0L)
        if (bpm <= 0 || millis <= 0L) return null
        return bpm to Instant.ofEpochMilli(millis)
    }

    fun setWatchPermStatus(
        context: Context,
        stepsGranted: Boolean,
        hrGranted: Boolean,
        bgGranted: Boolean,
        activeStreams: String,
        updatedAt: Instant,
    ) {
        prefs(context).edit()
            .putBoolean(WATCH_PERM_STEPS, stepsGranted)
            .putBoolean(WATCH_PERM_HR, hrGranted)
            .putBoolean(WATCH_PERM_BG, bgGranted)
            .putString(WATCH_ACTIVE_STREAMS, activeStreams)
            .putLong(WATCH_STATUS_AT, updatedAt.toEpochMilli())
            .apply()
    }

    fun watchStatusSummary(context: Context): String {
        val statusAt = prefs(context).getLong(WATCH_STATUS_AT, 0L)
        val latestHr = watchHeartRate(context)
        val latestSteps = watchDailySteps(context)
        val permPart = if (statusAt > 0L) {
            val stepsOk = prefs(context).getBoolean(WATCH_PERM_STEPS, false)
            val hrOk = prefs(context).getBoolean(WATCH_PERM_HR, false)
            val bgOk = prefs(context).getBoolean(WATCH_PERM_BG, false)
            if (stepsOk && hrOk && bgOk) {
                "Watch permissions: All granted (Steps ✓ HR ✓ BG ✓)"
            } else {
                "Watch permissions: Steps ${if (stepsOk) "✓" else "✗"} · HR ${if (hrOk) "✓" else "✗"} · BG ${if (bgOk) "✓" else "✗"}"
            }
        } else {
            "Watch permissions: Tap 'Ping / Sync Watch' to check"
        }
        val telemetryParts = mutableListOf<String>()
        latestHr?.let { (bpm, _) -> telemetryParts += "$bpm bpm" }
        latestSteps?.let { (steps, _) -> telemetryParts += "$steps steps" }
        return if (telemetryParts.isNotEmpty()) {
            "$permPart · Latest watch data: ${telemetryParts.joinToString(", ")}"
        } else {
            permPart
        }
    }

    private const val HISTORY_RUNNING = "history_running"
    private const val WATCH_STEPS = "watch_steps"
    private const val WATCH_STEPS_AT = "watch_steps_at"
    private const val WATCH_DELTA = "watch_step_delta"
    private const val WATCH_DELTA_AT = "watch_step_delta_at"
    private const val STEP_BASELINE = "step_baseline"
    private const val WATCH_BPM = "watch_bpm"
    private const val WATCH_BPM_AT = "watch_bpm_at"
    private const val WATCH_PERM_STEPS = "watch_perm_steps"
    private const val WATCH_PERM_HR = "watch_perm_hr"
    private const val WATCH_PERM_BG = "watch_perm_bg"
    private const val WATCH_ACTIVE_STREAMS = "watch_active_streams"
    private const val WATCH_STATUS_AT = "watch_status_at"
    private val HISTORY_METRICS = listOf(
        "heart_rate",
        "spo2",
        "steps",
        "skin_temp",
        "body_temp",
        "resting_hr",
        "glucose",
        "blood_pressure",
    )
}
