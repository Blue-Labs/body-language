package org.blue_labs.bodylanguage

import android.content.Context
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import java.time.temporal.ChronoUnit

internal data class SamsungOxygenRecord(
    val uid: String,
    val changedAt: Instant,
    val points: List<VitalPoint>,
    val deleted: Boolean = false,
)

internal data class SyncDestination(val base: String, val token: String) {
    override fun toString(): String = "SyncDestination(base=$base)"
}

internal fun encodeSamsungOxygenRecords(records: List<SamsungOxygenRecord>): String {
    val rows = JSONArray()
    for (record in records) {
        rows.put(JSONObject()
            .put("uid", record.uid)
            .put("changed_at", record.changedAt.toString())
            .put("deleted", record.deleted)
            .put("intervals", JSONArray(encodeVitalBatch(record.points, GatewayStore.SOURCE))))
    }
    return rows.toString()
}

internal class SamsungOxygenSync(private val context: Context) {
    suspend fun sync(force: Boolean): Int? = lock.withLock {
        if (!SamsungOxygen.available(context) && !force) return@withLock null
        val destination = GatewayStore.syncDestination(context)
        val checkpoint = GatewayStore.samsungOxygenCheckpoint(context, destination)
        val now = Instant.ofEpochMilli(Instant.now().toEpochMilli())
        val start = now.minus(7, ChronoUnit.DAYS)
        val remote = HealthSync(context)
        var sent = 0

        try {
            if (checkpoint == null || force) {
                var serverConfirmed = false
                if (!SamsungOxygen.read(context, start, now) { records ->
                        if (!serverConfirmed) {
                            remote.postSamsungOxygen(emptyList(), destination)
                            serverConfirmed = true
                        }
                        if (records.isNotEmpty()) {
                            sent += remote.postSamsungOxygen(records, destination)
                        }
                    }) return@withLock null
                if (!serverConfirmed) remote.postSamsungOxygen(emptyList(), destination)
            }
            if (checkpoint != null && now > checkpoint) {
                // Include the previous endpoint again for changes arriving on the same millisecond.
                if (!SamsungOxygen.readChanges(context, checkpoint, now) { records ->
                        if (records.isNotEmpty()) {
                            val count = remote.postSamsungOxygen(records, destination)
                            if (!force) sent += count
                        }
                    }) return@withLock null
            }
            // Write the checkpoint only after all pages were read and all writes acknowledged.
            if (checkpoint == null || now > checkpoint) {
                GatewayStore.setSamsungOxygenCheckpoint(context, destination, now)
            }
            legacyDestination = null
            legacyPoints = emptySet()
            sent
        } catch (_: SamsungOxygenRouteUnavailable) {
            // Older servers still accept the original interval batches. Never save a change
            // checkpoint for that endpoint: it cannot apply corrections/deletions by record ID.
            val points = mutableListOf<VitalPoint>()
            val since = if (force) start else now.minus(2, ChronoUnit.DAYS)
            if (!SamsungOxygen.read(context, since, now) { records ->
                    points += records.flatMap { it.points }
                }) return@withLock null
            val toSend = if (force || legacyDestination != destination) points else {
                points.filter { it !in legacyPoints }
            }
            val count = remote.postLegacySamsungOxygen(toSend, destination)
            legacyDestination = destination
            legacyPoints = points.toSet()
            count
        }
    }

    private companion object {
        val lock = Mutex()
        var legacyDestination: SyncDestination? = null
        var legacyPoints: Set<VitalPoint> = emptySet()
    }
}
