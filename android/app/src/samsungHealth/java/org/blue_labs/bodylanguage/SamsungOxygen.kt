package org.blue_labs.bodylanguage

import android.app.Activity
import android.content.Context
import android.content.pm.PackageManager
import com.samsung.android.sdk.health.data.HealthDataService
import com.samsung.android.sdk.health.data.data.ChangeType
import com.samsung.android.sdk.health.data.data.HealthDataPoint
import com.samsung.android.sdk.health.data.error.ResolvablePlatformException
import com.samsung.android.sdk.health.data.permission.AccessType
import com.samsung.android.sdk.health.data.permission.Permission
import com.samsung.android.sdk.health.data.request.DataType
import com.samsung.android.sdk.health.data.request.DataTypes
import com.samsung.android.sdk.health.data.request.InstantTimeFilter
import java.time.Duration
import java.time.Instant

internal object SamsungOxygen {
    const val included = true
    private val oxygenPermission = Permission.of(DataTypes.BLOOD_OXYGEN, AccessType.READ)
    private val permissions = setOf(oxygenPermission)

    fun available(context: Context): Boolean = try {
        @Suppress("DEPRECATION")
        context.packageManager.getApplicationInfo("com.sec.android.app.shealth", 0).enabled
    } catch (_: PackageManager.NameNotFoundException) {
        false
    }

    suspend fun requestPermission(activity: Activity): Boolean {
        val store = HealthDataService.getStore(activity)
        return oxygenPermission in store.getGrantedPermissions(permissions) ||
            oxygenPermission in store.requestPermissions(permissions, activity)
    }

    fun resolution(activity: Activity, error: Exception): (() -> Unit)? =
        (error as? ResolvablePlatformException)?.takeIf { it.hasResolution }?.let {
            { it.resolve(activity) }
        }

    suspend fun read(
        context: Context, since: Instant, until: Instant,
        consume: suspend (List<SamsungOxygenRecord>) -> Unit,
    ): Boolean {
        val store = HealthDataService.getStore(context)
        if (oxygenPermission !in store.getGrantedPermissions(permissions)) return false
        readPages { token ->
            val request = DataTypes.BLOOD_OXYGEN.readDataRequestBuilder
                .setInstantTimeFilter(InstantTimeFilter.of(since, until))
                .setPageSize(50)
                .apply { token?.let { setPageToken(it) } }
                .build()
            val page = store.readData(request)
            consume(page.dataList.mapNotNull { record ->
                val points = intervals(record)
                // Single values are not part of this import; Health Connect handles its own spots.
                if (points.isEmpty()) null else series(record, record.updateTime ?: record.startTime, points)
            })
            page.pageToken
        }
        return true
    }

    suspend fun readChanges(
        context: Context, since: Instant, until: Instant,
        consume: suspend (List<SamsungOxygenRecord>) -> Unit,
    ): Boolean {
        val store = HealthDataService.getStore(context)
        if (oxygenPermission !in store.getGrantedPermissions(permissions)) return false
        readPages { token ->
            val request = DataTypes.BLOOD_OXYGEN.changedDataRequestBuilder
                .setChangeTimeFilter(InstantTimeFilter.of(since, until, true, true))
                .setPageSize(50)
                .apply { token?.let { setPageToken(it) } }
                .build()
            val page = store.readChanges(request)
            consume(page.dataList.map { change ->
                when (change.changeType) {
                    ChangeType.UPSERT -> {
                        val record = checkNotNull(change.upsertDataPoint)
                        series(record, change.changeTime, intervals(record))
                    }
                    ChangeType.DELETE -> SamsungOxygenRecord(
                        checkNotNull(change.deleteDataUid), change.changeTime, emptyList(), deleted = true,
                    )
                }
            })
            page.pageToken
        }
        return true
    }

    private fun series(record: HealthDataPoint, changedAt: Instant?, points: List<VitalPoint>) =
        SamsungOxygenRecord(checkNotNull(record.uid), checkNotNull(changedAt), points)

    private fun intervals(record: HealthDataPoint): List<VitalPoint> =
        record.getValue(DataType.BloodOxygenType.SERIES_DATA).orEmpty().mapNotNull { interval ->
            val start = interval.startTime
            val end = interval.endTime
            val value = interval.oxygenSaturation.toDouble()
            val low = interval.min.toDouble()
            val high = interval.max.toDouble()
            if (start >= end || low <= 0.0 || high !in low..100.0 || value !in low..high) {
                return@mapNotNull null
            }
            // Replace whole series, including intervals that straddle the query boundary.
            val middle = start.plusMillis(Duration.between(start, end).toMillis() / 2)
            VitalPoint("spo2", value, "%", middle, source = "samsung_sleep_oxygen",
                oxygenInterval = OxygenInterval(start, end, low, high))
        }.distinctBy { it.recordedAt }

    private suspend fun readPages(read: suspend (String?) -> String?) {
        val tokens = mutableSetOf<String>()
        var token: String? = null
        do {
            token = read(token)?.takeUnless { it.isBlank() }
            check(token == null || tokens.add(token)) { "Samsung Health repeated a page token." }
        } while (token != null)
    }
}
