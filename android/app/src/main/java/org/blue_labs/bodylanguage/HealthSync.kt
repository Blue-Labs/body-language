package org.blue_labs.bodylanguage

import android.content.Context
import android.os.Build
import android.util.Log
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.permission.HealthPermission
import androidx.health.connect.client.records.BloodGlucoseRecord
import androidx.health.connect.client.records.BloodPressureRecord
import androidx.health.connect.client.records.BodyTemperatureRecord
import androidx.health.connect.client.records.HeartRateRecord
import androidx.health.connect.client.records.OxygenSaturationRecord
import androidx.health.connect.client.records.Record
import androidx.health.connect.client.records.RestingHeartRateRecord
import androidx.health.connect.client.records.SkinTemperatureRecord
import androidx.health.connect.client.records.StepsRecord
import androidx.health.connect.client.records.metadata.DataOrigin
import androidx.health.connect.client.records.metadata.Device
import androidx.health.connect.client.request.AggregateGroupByPeriodRequest
import androidx.health.connect.client.request.AggregateRequest
import androidx.health.connect.client.request.ReadRecordsRequest
import androidx.health.connect.client.time.TimeRangeFilter
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.BufferedReader
import java.io.IOException
import java.io.OutputStreamWriter
import java.net.HttpURLConnection
import java.net.URL
import java.time.Instant
import java.time.LocalDate
import java.time.Period
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.temporal.ChronoUnit
import kotlin.reflect.KClass

internal data class BackfillSummary(
    val heartRate: Int,
    val spo2: Int,
    val steps: Int,
    val skinTemp: Int,
    val glucose: Int,
    val bloodPressure: Int,
    val glucoseAllowed: Boolean,
    val bloodPressureAllowed: Boolean,
) {
    fun describe(): String {
        val total = heartRate + spo2 + steps + skinTemp + glucose + bloodPressure
        val counts = "Stored $total · heart rate $heartRate · SpO2 $spo2 · step days $steps · skin $skinTemp · glucose $glucose · blood pressure $bloodPressure"
        val missing = mutableListOf<String>()
        if (!glucoseAllowed) missing += "glucose permission is off"
        if (!bloodPressureAllowed) missing += "blood pressure permission is off"
        if (missing.isNotEmpty()) return counts + " · " + missing.joinToString(" · ")
        if (total == 0) return "Health Connect had no readings to store. $counts"
        return counts
    }
}

internal data class SyncSummary(
    val ingested: Int,
    val heartRateBpm: Int?,
    val spo2Percent: Double?,
    val steps: Long?,
    val skinTempC: Double?,
    val bodyTempC: Double?,
    val glucoseMgDl: Int?,
    val bloodPressure: String?,
)

internal class HealthSync(private val context: Context) {
    suspend fun sync(): SyncSummary {
        val availability = HealthConnectClient.getSdkStatus(context)
        if (availability != HealthConnectClient.SDK_AVAILABLE) {
            error("Health Connect is not available (status $availability)")
        }
        val client = HealthConnectClient.getOrCreate(context)
        val granted = client.permissionController.getGrantedPermissions()
        if (READ_PERMISSIONS.any { it !in granted }) {
            throw SecurityException("Health Connect read permission is missing")
        }
        val glucoseAllowed = GLUCOSE_PERMISSION in granted
        val bloodPressureAllowed = BLOOD_PRESSURE_PERMISSION in granted
        val spo2Allowed = SPO2_PERMISSION in granted
        val skinAllowed = SKIN_PERMISSION in granted
        val bodyTempAllowed = BODY_TEMP_PERMISSION in granted
        val restingHrAllowed = RESTING_HR_PERMISSION in granted

        val now = Instant.now()
        val points = mutableListOf<VitalPoint>()
        val heart = readHeartRate(client, now)
        val resting = if (restingHrAllowed) readRestingHeartRate(client, now) else emptyList()
        points += resting
        val oxygen = if (spo2Allowed) readSpo2(client, now) else emptyList()
        points += oxygen
        val skin = if (skinAllowed) readSkinTemperature(client, now) else null
        if (skin != null) points += skin
        val bodyTemp = if (bodyTempAllowed) readBodyTemperature(client, now) else null
        if (bodyTemp != null) points += bodyTemp
        val stepPoints = readStepsToday(client, now)
        points += stepPoints
        val glucose = if (glucoseAllowed) readGlucose(client, now) else emptyList()
        points += glucose
        val bloodPressure = if (bloodPressureAllowed) readBloodPressure(client, now) else emptyList()
        points += bloodPressure

        val ingested = if (points.isEmpty()) 0 else post(points)
        val heartIngested = deliverHeartRate(heart)
        resting.lastOrNull()?.let { GatewayStore.setCursor(context, "resting_hr", it.recordedAt) }
        oxygen.lastOrNull()?.let { GatewayStore.setCursor(context, "spo2", it.recordedAt) }
        if (skin != null) GatewayStore.setCursor(context, "skin_temp", skin.recordedAt)
        if (bodyTemp != null) GatewayStore.setCursor(context, "body_temp", bodyTemp.recordedAt)
        glucose.lastOrNull()?.let { GatewayStore.setCursor(context, "glucose", it.recordedAt) }
        bloodPressure.maxByOrNull { it.recordedAt }?.let {
            GatewayStore.setCursor(context, "blood_pressure", it.recordedAt)
        }
        return SyncSummary(
            ingested = ingested + heartIngested,
            heartRateBpm = heart.points.lastOrNull()?.value?.toInt(),
            spo2Percent = oxygen.lastOrNull()?.value,
            steps = stepPoints.maxOfOrNull { it.value.toLong() },
            skinTempC = skin?.value,
            bodyTempC = bodyTemp?.value,
            glucoseMgDl = glucose.lastOrNull()?.value?.toInt(),
            bloodPressure = bloodPressureLabel(bloodPressure),
        )
    }

    suspend fun backfill(resume: Boolean, onProgress: (String) -> Unit): BackfillSummary {
        val availability = HealthConnectClient.getSdkStatus(context)
        if (availability != HealthConnectClient.SDK_AVAILABLE) {
            error("Health Connect is not available (status $availability)")
        }
        val client = HealthConnectClient.getOrCreate(context)
        val granted = client.permissionController.getGrantedPermissions()
        if (READ_PERMISSIONS.any { it !in granted }) {
            throw SecurityException("Health Connect read permission is missing")
        }
        val glucoseAllowed = GLUCOSE_PERMISSION in granted
        val bloodPressureAllowed = BLOOD_PRESSURE_PERMISSION in granted
        val spo2Allowed = SPO2_PERMISSION in granted
        val skinAllowed = SKIN_PERMISSION in granted
        val bodyTempAllowed = BODY_TEMP_PERMISSION in granted
        val restingHrAllowed = RESTING_HR_PERMISSION in granted
        post(emptyList(), history = true)
        if (!resume) GatewayStore.clearHistoryCursors(context)
        GatewayStore.setHistoryRunning(context, true)
        var heart = 0
        var oxygen = 0
        var steps = 0
        var skin = 0
        var glucose = 0
        var bloodPressure = 0
        fun report() {
            onProgress(
                "Backfill stored ${heart + oxygen + steps + skin + glucose + bloodPressure}" +
                    " · heart rate $heart · SpO2 $oxygen · step days $steps · skin $skin · glucose $glucose · blood pressure $bloodPressure",
            )
        }
        report()
        heart = backfillHeartRate(client, resume) { count ->
            heart = count
            report()
        }
        if (spo2Allowed) {
            oxygen = backfillSpo2(client, resume) { count ->
                oxygen = count
                report()
            }
        }
        steps = backfillSteps(client, resume) { count ->
            steps = count
            report()
        }
        if (skinAllowed) {
            skin = backfillSkinTemperature(client, resume) { count ->
                skin = count
                report()
            }
        }
        if (bodyTempAllowed) {
            backfillBodyTemperature(client, resume) { }
        }
        if (restingHrAllowed) {
            backfillRestingHeartRate(client, resume) { }
        }
        if (glucoseAllowed) {
            glucose = backfillGlucose(client, resume) { count ->
                glucose = count
                report()
            }
        }
        if (bloodPressureAllowed) {
            bloodPressure = backfillBloodPressure(client, resume) { count ->
                bloodPressure = count
                report()
            }
        }
        GatewayStore.setHistoryRunning(context, false)
        val summary = BackfillSummary(
            heart,
            oxygen,
            steps,
            skin,
            glucose,
            bloodPressure,
            glucoseAllowed,
            bloodPressureAllowed,
        )
        onProgress(summary.describe())
        return summary
    }

    private suspend fun readHeartRate(client: HealthConnectClient, now: Instant): HeartRead {
        // Re-read the recent window on every sync, reaching back past the stored
        // cursor (up to 48 hours) so delayed multi-hour Samsung Health flushes
        // overnight or while locked never leave hourly gaps.
        val catchup = !GatewayStore.flag(context, HEART_CATCHUP)
        val cursor = GatewayStore.cursor(context, "heart_rate")
        val rolling = now.minus(12, ChronoUnit.HOURS)
        val earliest = now.minus(48, ChronoUnit.HOURS)
        val cursorLookback = if (cursor.epochSecond > 0L) {
            maxOf(cursor.minus(2, ChronoUnit.HOURS), earliest)
        } else {
            rolling
        }
        val since = if (catchup) earliest else minOf(rolling, cursorLookback)
        val until = now.plusSeconds(2)
        val byTime = linkedMapOf<Instant, VitalPoint>()
        val complete = readPages(client, HeartRateRecord::class, since, until) { records ->
            for (record in records) {
                val samples = record.samples
                val first = samples.minByOrNull { it.time }?.time
                val last = samples.maxByOrNull { it.time }?.time
                val device = record.metadata.device
                Log.i(
                    TAG,
                    "hr ${record.startTime}..${record.endTime} samples=${samples.size} " +
                        "first=$first last=$last device=${deviceLabel(device?.type)} " +
                        "model=${device?.model} pkg=${record.metadata.dataOrigin.packageName}",
                )
                for (sample in samples) {
                    if (!sample.time.isAfter(since) || sample.time.isAfter(until)) continue
                    if (sample.beatsPerMinute !in 25..240) continue
                    byTime[sample.time] = VitalPoint(
                        metricType = "heart_rate",
                        value = sample.beatsPerMinute.toDouble(),
                        unit = "bpm",
                        recordedAt = sample.time,
                        source = sourceFor(record.metadata.dataOrigin.packageName, device?.type),
                    )
                }
            }
        }
        val points = byTime.values.sortedBy { it.recordedAt }
        return HeartRead(
            points = points,
            markCaughtUp = catchup && complete && points.isNotEmpty(),
        )
    }

    private suspend fun deliverHeartRate(heart: HeartRead): Int {
        var sent = 0
        var index = 0
        while (index < heart.points.size) {
            val end = minOf(index + POST_CHUNK, heart.points.size)
            val chunk = heart.points.subList(index, end)
            sent += post(chunk, history = true)
            val cursor = GatewayStore.cursor(context, "heart_rate")
            if (end == heart.points.size && chunk.last().recordedAt.isAfter(cursor)) {
                post(listOf(chunk.last()), history = false)
            }
            if (cursor.epochSecond <= 0L || chunk.last().recordedAt.isAfter(cursor)) {
                GatewayStore.setCursor(context, "heart_rate", chunk.last().recordedAt)
            }
            index = end
        }
        if (heart.markCaughtUp) GatewayStore.setFlag(context, HEART_CATCHUP, true)
        return sent
    }

    private suspend fun readSpo2(client: HealthConnectClient, now: Instant): List<VitalPoint> {
        val since = cursorOr(now, "spo2", hours = 24)
        if (since >= now) return emptyList()
        val points = mutableListOf<VitalPoint>()
        val complete = readPages(client, OxygenSaturationRecord::class, since, now) { records ->
            points += records.mapNotNull { record ->
                val percent = spo2Percent(record.percentage.value)
                if (record.time <= since || record.time > now || percent !in 50.0..100.0) {
                    return@mapNotNull null
                }
                VitalPoint(
                    "spo2", percent, "%", record.time,
                    source = sourceFor(record.metadata.dataOrigin.packageName, record.metadata.device?.type),
                )
            }
        }
        return if (complete) points.sortedBy { it.recordedAt } else emptyList()
    }

    private suspend fun readRestingHeartRate(client: HealthConnectClient, now: Instant): List<VitalPoint> {
        val since = cursorOr(now, "resting_hr", hours = 24)
        val response = client.readRecords(
            ReadRecordsRequest(
                recordType = RestingHeartRateRecord::class,
                timeRangeFilter = TimeRangeFilter.between(since, now),
                ascendingOrder = false,
                pageSize = 5,
            ),
        )
        val record = response.records.maxByOrNull { it.time } ?: return emptyList()
        if (!record.time.isAfter(since)) return emptyList()
        if (record.beatsPerMinute !in 25..240) return emptyList()
        return listOf(
            VitalPoint(
                metricType = "heart_rate",
                value = record.beatsPerMinute.toDouble(),
                unit = "bpm",
                recordedAt = record.time,
                source = sourceFor(record.metadata.dataOrigin.packageName, record.metadata.device?.type),
            ),
        )
    }

    private suspend fun readBodyTemperature(client: HealthConnectClient, now: Instant): VitalPoint? {
        val since = cursorOr(now, "body_temp", hours = 24)
        val response = client.readRecords(
            ReadRecordsRequest(
                recordType = BodyTemperatureRecord::class,
                timeRangeFilter = TimeRangeFilter.between(since, now),
                ascendingOrder = false,
                pageSize = 5,
            ),
        )
        val record = response.records.maxByOrNull { it.time } ?: return null
        if (!record.time.isAfter(since)) return null
        val celsius = record.temperature.inCelsius
        if (celsius !in 30.0..45.0) return null
        return VitalPoint(
            "body_temp",
            celsius,
            "C",
            record.time,
            source = sourceFor(record.metadata.dataOrigin.packageName, record.metadata.device?.type),
        )
    }

    private suspend fun readSkinTemperature(client: HealthConnectClient, now: Instant): VitalPoint? {
        val since = cursorOr(now, "skin_temp", hours = 24)
        val response = client.readRecords(
            ReadRecordsRequest(
                recordType = SkinTemperatureRecord::class,
                timeRangeFilter = TimeRangeFilter.between(since, now),
                ascendingOrder = false,
                pageSize = 5,
            ),
        )
        val record = response.records.maxByOrNull { it.endTime } ?: return null
        val delta = record.deltas.maxByOrNull { it.time } ?: return null
        if (!delta.time.isAfter(since)) return null
        val baseline = record.baseline?.inCelsius
        val celsius = if (baseline != null) {
            baseline + delta.delta.inCelsius
        } else if (delta.delta.inCelsius in 20.0..45.0) {
            delta.delta.inCelsius
        } else {
            return null
        }
        if (celsius !in 20.0..45.0) return null
        return VitalPoint(
            "skin_temp",
            celsius,
            "C",
            delta.time,
            source = sourceFor(record.metadata.dataOrigin.packageName, record.metadata.device?.type),
        )
    }

    private suspend fun readGlucose(client: HealthConnectClient, now: Instant): List<VitalPoint> {
        val since = cursorOr(now, "glucose", hours = 12)
        val response = client.readRecords(
            ReadRecordsRequest(
                recordType = BloodGlucoseRecord::class,
                timeRangeFilter = TimeRangeFilter.between(since, now),
                ascendingOrder = true,
                pageSize = 200,
            ),
        )
        val samples = response.records
            .map { record -> record.time to record.level.inMilligramsPerDeciliter }
            .filter { (time, mgDl) -> time.isAfter(since) && mgDl in 20.0..600.0 }
            .sortedBy { it.first }
            .takeLast(120)
        var previous: Pair<Instant, Double>? = null
        return samples.map { (time, mgDl) ->
            val earlier = previous
            val rate = if (earlier == null) {
                0.0
            } else {
                val minutes = (time.epochSecond - earlier.first.epochSecond) / 60.0
                if (minutes in 1.0..20.0) (mgDl - earlier.second) / minutes else 0.0
            }
            previous = time to mgDl
            VitalPoint(
                metricType = "glucose",
                value = mgDl,
                unit = "mg/dL",
                recordedAt = time,
                source = "dexcom_g7",
                trendArrow = arrowForRate(rate),
                rateOfChange = rate,
            )
        }
    }

    private fun arrowForRate(rate: Double): String {
        return when {
            rate >= 3.0 -> "↑↑"
            rate >= 2.0 -> "↑"
            rate >= 1.0 -> "↗"
            rate <= -3.0 -> "↓↓"
            rate <= -2.0 -> "↓"
            rate <= -1.0 -> "↘"
            else -> "→"
        }
    }

    suspend fun ingestWatchDailySteps(steps: Long, recordedAt: Instant) {
        if (steps <= 0L) return
        if (!GatewayStore.setWatchDailySteps(context, steps, recordedAt)) return
        post(
            listOf(
                VitalPoint(
                    metricType = "steps",
                    value = steps.toDouble(),
                    unit = "steps",
                    recordedAt = recordedAt,
                    source = WATCH_DAILY,
                ),
            ),
            history = false,
        )
    }

    suspend fun ingestWatchHeartRate(samples: List<Pair<Instant, Int>>) {
        val points = samples
            .filter { (_, bpm) -> bpm in 25..240 }
            .sortedBy { it.first }
            .map { (time, bpm) ->
                VitalPoint(
                    metricType = "heart_rate",
                    value = bpm.toDouble(),
                    unit = "bpm",
                    recordedAt = time,
                    source = "galaxy_watch_9",
                )
            }
        if (points.isEmpty()) return
        if (points.size > 1) {
            post(points.dropLast(1), history = true)
        }
        post(listOf(points.last()), history = false)
    }

    private suspend fun readStepsToday(client: HealthConnectClient, now: Instant): List<VitalPoint> {
        val zone = ZoneId.systemDefault()
        val day = now.atZone(zone).toLocalDate()
        val start = day.atStartOfDay(zone).toInstant()
        val end = day.plusDays(1).atStartOfDay(zone).toInstant()
        val samsung = samsungDailySteps(client, start, end, zone)[day]
        val phone = if (samsung != null) {
            VitalPoint("steps", samsung.toDouble(), "steps", now, SAMSUNG_DAILY)
        } else {
            val count = if (start.isBefore(now)) aggregateSteps(client, start, now) else null
            count?.let { VitalPoint("steps", it.toDouble(), "steps", now, CONNECT_DAILY) }
        }
        val watch = GatewayStore.watchDailySteps(context)
            ?.takeIf { (_, recordedAt) -> recordedAt >= start && recordedAt <= now }
            ?.let { (count, recordedAt) ->
                VitalPoint("steps", count.toDouble(), "steps", recordedAt, WATCH_DAILY)
            }
        val points = listOfNotNull(phone, watch)
        Log.i(
            TAG,
            "steps today=${points.maxOfOrNull { it.value.toLong() }} " +
                points.joinToString { "${it.source}=${it.value.toLong()}" },
        )
        return points
    }

    private suspend fun samsungDailySteps(
        client: HealthConnectClient,
        start: Instant,
        end: Instant,
        zone: ZoneId,
    ): Map<LocalDate, Long> {
        val daily = mutableMapOf<LocalDate, StepsRecord>()
        val complete = readPages(client, StepsRecord::class, start, end, setOf(SAMSUNG_HEALTH)) { records ->
            for (record in records) {
                // Samsung exports its already-merged daily total as one midnight-to-midnight
                // record. Aggregating it alongside intraday phone samples counts steps twice.
                val day = record.startTime.atZone(zone).toLocalDate()
                val dayEnd = day.plusDays(1).atStartOfDay(zone).toInstant()
                if (record.startTime < start || dayEnd > end) continue
                if (record.startTime != day.atStartOfDay(zone).toInstant()) continue
                if (record.endTime < dayEnd.minusMillis(1) || record.endTime > dayEnd) continue
                val previous = daily[day]
                if (previous == null || record.metadata.lastModifiedTime > previous.metadata.lastModifiedTime) {
                    daily[day] = record
                }
            }
        }
        return if (complete) daily.mapValues { it.value.count } else emptyMap()
    }

    private fun sourceFor(packageName: String, deviceType: Int?): String {
        val pkg = packageName.lowercase()
        val samsungOrigin = "samsung" in pkg || "shealth" in pkg
        val googleOrigin = "fitbit" in pkg || "fitness" in pkg || "google" in pkg
        val samsungPhone = Build.MANUFACTURER.equals("samsung", ignoreCase = true)
        val googlePhone = Build.MANUFACTURER.equals("google", ignoreCase = true)
        return when {
            samsungOrigin && deviceType == Device.TYPE_PHONE -> "s26_phone"
            samsungOrigin -> "galaxy_watch_9"
            googleOrigin && deviceType == Device.TYPE_WATCH -> "pixel_watch"
            googleOrigin && deviceType == Device.TYPE_PHONE -> "pixel_phone"
            googleOrigin -> "google_health"
            samsungPhone && deviceType == Device.TYPE_PHONE -> "s26_phone"
            samsungPhone && deviceType == Device.TYPE_WATCH -> "galaxy_watch_9"
            googlePhone && deviceType == Device.TYPE_PHONE -> "pixel_phone"
            googlePhone && deviceType == Device.TYPE_WATCH -> "pixel_watch"
            googlePhone -> "google_health"
            deviceType == Device.TYPE_WATCH -> "watch"
            deviceType == Device.TYPE_PHONE -> "phone"
            else -> "health_connect"
        }
    }

    private suspend fun aggregateSteps(client: HealthConnectClient, start: Instant, end: Instant): Long? {
        val result = client.aggregate(
            AggregateRequest(
                metrics = setOf(StepsRecord.COUNT_TOTAL),
                timeRangeFilter = TimeRangeFilter.between(start, end),
            ),
        )
        return result[StepsRecord.COUNT_TOTAL]
    }

    private fun deviceLabel(type: Int?): String {
        return when (type) {
            Device.TYPE_WATCH -> "watch"
            Device.TYPE_PHONE -> "phone"
            null -> "none"
            else -> type.toString()
        }
    }

    private suspend fun backfillHeartRate(
        client: HealthConnectClient,
        resume: Boolean,
        onCount: (Int) -> Unit,
    ): Int {
        val end = Instant.now()
        val start = historyStart("heart_rate", resume, end)
        if (!start.isBefore(end)) return 0
        var sent = 0
        readPages(client, HeartRateRecord::class, start, end) { records ->
            val points = records.flatMap { record ->
                record.samples.mapNotNull { sample ->
                    if (!sample.time.isAfter(start) || sample.time.isAfter(end)) return@mapNotNull null
                    if (sample.beatsPerMinute !in 25..240) return@mapNotNull null
                    VitalPoint(
                        metricType = "heart_rate",
                        value = sample.beatsPerMinute.toDouble(),
                        unit = "bpm",
                        recordedAt = sample.time,
                        source = sourceFor(record.metadata.dataOrigin.packageName, record.metadata.device?.type),
                    )
                }
            }
            sent += postHistory("heart_rate", points)
            onCount(sent)
        }
        return sent
    }

    private suspend fun backfillSpo2(
        client: HealthConnectClient,
        resume: Boolean,
        onCount: (Int) -> Unit,
    ): Int {
        val end = Instant.now()
        val start = historyStart("spo2", resume, end)
        if (!start.isBefore(end)) return 0
        var sent = 0
        readPages(client, OxygenSaturationRecord::class, start, end) { records ->
            val points = records.mapNotNull { record ->
                if (!record.time.isAfter(start) || record.time.isAfter(end)) return@mapNotNull null
                val percent = spo2Percent(record.percentage.value)
                if (percent !in 50.0..100.0) return@mapNotNull null
                VitalPoint(
                    "spo2",
                    percent,
                    "%",
                    record.time,
                    source = sourceFor(record.metadata.dataOrigin.packageName, record.metadata.device?.type),
                )
            }
            sent += postHistory("spo2", points)
            onCount(sent)
        }
        return sent
    }

    private suspend fun backfillSkinTemperature(
        client: HealthConnectClient,
        resume: Boolean,
        onCount: (Int) -> Unit,
    ): Int {
        val end = Instant.now()
        val start = historyStart("skin_temp", resume, end)
        if (!start.isBefore(end)) return 0
        var sent = 0
        readPages(client, SkinTemperatureRecord::class, start, end) { records ->
            val points = records.flatMap { record ->
                val baseline = record.baseline?.inCelsius
                record.deltas.mapNotNull { delta ->
                    if (!delta.time.isAfter(start) || delta.time.isAfter(end)) return@mapNotNull null
                    val celsius = if (baseline != null) {
                        baseline + delta.delta.inCelsius
                    } else if (delta.delta.inCelsius in 20.0..45.0) {
                        delta.delta.inCelsius
                    } else {
                        return@mapNotNull null
                    }
                    if (celsius !in 20.0..45.0) return@mapNotNull null
                    VitalPoint(
                        "skin_temp",
                        celsius,
                        "C",
                        delta.time,
                        source = sourceFor(record.metadata.dataOrigin.packageName, record.metadata.device?.type),
                    )
                }
            }
            sent += postHistory("skin_temp", points)
            onCount(sent)
        }
        return sent
    }

    private suspend fun backfillBodyTemperature(
        client: HealthConnectClient,
        resume: Boolean,
        onCount: (Int) -> Unit,
    ): Int {
        val end = Instant.now()
        val start = historyStart("body_temp", resume, end)
        if (!start.isBefore(end)) return 0
        var sent = 0
        readPages(client, BodyTemperatureRecord::class, start, end) { records ->
            val points = records.mapNotNull { record ->
                if (!record.time.isAfter(start) || record.time.isAfter(end)) return@mapNotNull null
                val celsius = record.temperature.inCelsius
                if (celsius !in 30.0..45.0) return@mapNotNull null
                VitalPoint(
                    "body_temp",
                    celsius,
                    "C",
                    record.time,
                    source = sourceFor(record.metadata.dataOrigin.packageName, record.metadata.device?.type),
                )
            }
            sent += postHistory("body_temp", points)
            onCount(sent)
        }
        return sent
    }

    private suspend fun backfillRestingHeartRate(
        client: HealthConnectClient,
        resume: Boolean,
        onCount: (Int) -> Unit,
    ): Int {
        val end = Instant.now()
        val start = historyStart("resting_hr", resume, end)
        if (!start.isBefore(end)) return 0
        var sent = 0
        readPages(client, RestingHeartRateRecord::class, start, end) { records ->
            val points = records.mapNotNull { record ->
                if (!record.time.isAfter(start) || record.time.isAfter(end)) return@mapNotNull null
                if (record.beatsPerMinute !in 25..240) return@mapNotNull null
                VitalPoint(
                    metricType = "heart_rate",
                    value = record.beatsPerMinute.toDouble(),
                    unit = "bpm",
                    recordedAt = record.time,
                    source = sourceFor(record.metadata.dataOrigin.packageName, record.metadata.device?.type),
                )
            }
            sent += postHistory("resting_hr", points)
            onCount(sent)
        }
        return sent
    }

    private suspend fun backfillGlucose(
        client: HealthConnectClient,
        resume: Boolean,
        onCount: (Int) -> Unit,
    ): Int {
        val end = Instant.now()
        val start = historyStart("glucose", resume, end)
        if (!start.isBefore(end)) return 0
        var sent = 0
        var previous: Pair<Instant, Double>? = null
        readPages(client, BloodGlucoseRecord::class, start, end) { records ->
            val samples = records
                .map { record -> record.time to record.level.inMilligramsPerDeciliter }
                .filter { (time, mgDl) -> time.isAfter(start) && !time.isAfter(end) && mgDl in 20.0..600.0 }
                .sortedBy { it.first }
            val points = samples.map { (time, mgDl) ->
                val earlier = previous
                val rate = if (earlier == null) {
                    0.0
                } else {
                    val minutes = (time.epochSecond - earlier.first.epochSecond) / 60.0
                    if (minutes in 1.0..20.0) (mgDl - earlier.second) / minutes else 0.0
                }
                previous = time to mgDl
                VitalPoint(
                    metricType = "glucose",
                    value = mgDl,
                    unit = "mg/dL",
                    recordedAt = time,
                    source = "dexcom_g7",
                    trendArrow = arrowForRate(rate),
                    rateOfChange = rate,
                )
            }
            sent += postHistory("glucose", points)
            onCount(sent)
        }
        return sent
    }

    private suspend fun readBloodPressure(client: HealthConnectClient, now: Instant): List<VitalPoint> {
        val since = cursorOr(now, "blood_pressure", hours = 24)
        val response = client.readRecords(
            ReadRecordsRequest(
                recordType = BloodPressureRecord::class,
                timeRangeFilter = TimeRangeFilter.between(since, now),
                ascendingOrder = false,
                pageSize = 5,
            ),
        )
        val record = response.records.maxByOrNull { it.time } ?: return emptyList()
        if (!record.time.isAfter(since)) return emptyList()
        return bloodPressurePoints(record) ?: emptyList()
    }

    private suspend fun backfillBloodPressure(
        client: HealthConnectClient,
        resume: Boolean,
        onCount: (Int) -> Unit,
    ): Int {
        val end = Instant.now()
        val start = historyStart("blood_pressure", resume, end)
        if (!start.isBefore(end)) return 0
        var sent = 0
        readPages(client, BloodPressureRecord::class, start, end) { records ->
            val points = records.flatMap { record ->
                if (!record.time.isAfter(start) || record.time.isAfter(end)) emptyList()
                else bloodPressurePoints(record).orEmpty()
            }
            sent += postHistory("blood_pressure", points)
            onCount(sent / 2)
        }
        return sent / 2
    }

    private fun bloodPressurePoints(record: BloodPressureRecord): List<VitalPoint>? {
        val systolic = record.systolic.inMillimetersOfMercury
        val diastolic = record.diastolic.inMillimetersOfMercury
        if (systolic !in 70.0..250.0 || diastolic !in 40.0..150.0 || systolic <= diastolic) return null
        return listOf(
            VitalPoint("blood_pressure_systolic", systolic, "mmHg", record.time),
            VitalPoint("blood_pressure_diastolic", diastolic, "mmHg", record.time),
        )
    }

    private fun bloodPressureLabel(points: List<VitalPoint>): String? {
        val systolic = points.lastOrNull { it.metricType == "blood_pressure_systolic" } ?: return null
        val diastolic = points.lastOrNull { it.metricType == "blood_pressure_diastolic" } ?: return null
        return "${systolic.value.toInt()}/${diastolic.value.toInt()}"
    }

    private suspend fun backfillSteps(
        client: HealthConnectClient,
        resume: Boolean,
        onCount: (Int) -> Unit,
    ): Int {
        val zone = ZoneId.systemDefault()
        val today = LocalDate.now(zone)
        val oldest = today.minusYears(10)
        val startDate = if (!resume) {
            oldest
        } else {
            GatewayStore.historyCursor(context, "steps")?.atZone(zone)?.toLocalDate() ?: oldest
        }
        var day = startDate
        // The live sync owns the partial day; history only imports finished days.
        val endDay = today.minusDays(1)
        var sent = 0
        while (!day.isAfter(endDay)) {
            val chunkLast = minOf(day.plusDays(89), endDay)
            val chunkStart = day.atStartOfDay()
            val chunkEnd = chunkLast.plusDays(1).atStartOfDay()
            if (chunkStart.isBefore(chunkEnd)) {
                val startInstant = chunkStart.atZone(zone).toInstant()
                val endInstant = chunkEnd.atZone(zone).toInstant()
                val samsung = samsungDailySteps(client, startInstant, endInstant, zone)
                val grouped = client.aggregateGroupByPeriod(
                    AggregateGroupByPeriodRequest(
                        metrics = setOf(StepsRecord.COUNT_TOTAL),
                        timeRangeFilter = TimeRangeFilter.between(chunkStart, chunkEnd),
                        timeRangeSlicer = Period.ofDays(1),
                    ),
                )
                val aggregateByDay = grouped.mapNotNull { bucket ->
                    val count = bucket.result[StepsRecord.COUNT_TOTAL] ?: return@mapNotNull null
                    bucket.startTime.toLocalDate() to count
                }.toMap()
                val points = (samsung.keys + aggregateByDay.keys).sorted().map { date ->
                    val samsungCount = samsung[date]
                    val count = samsungCount ?: aggregateByDay.getValue(date)
                    val stamp = date.plusDays(1).atStartOfDay(zone).toInstant().minusMillis(1)
                    val source = if (samsungCount != null) SAMSUNG_DAILY else CONNECT_DAILY
                    VitalPoint("steps", count.toDouble(), "steps", stamp, source)
                }
                sent += postHistory("steps", points)
                onCount(sent)
            }
            day = chunkLast.plusDays(1)
        }
        return sent
    }

    private suspend fun <T : Record> readPages(
        client: HealthConnectClient,
        type: KClass<T>,
        start: Instant,
        end: Instant,
        origins: Set<DataOrigin> = emptySet(),
        accept: suspend (List<T>) -> Unit,
    ): Boolean {
        var token: String? = null
        var pages = 0
        while (pages < 10_000) {
            val response = client.readRecords(
                ReadRecordsRequest(
                    recordType = type,
                    timeRangeFilter = TimeRangeFilter.between(start, end),
                    dataOriginFilter = origins,
                    ascendingOrder = true,
                    pageSize = 1_000,
                    pageToken = token,
                ),
            )
            if (response.records.isNotEmpty()) accept(response.records)
            val next = response.pageToken
            if (next.isNullOrEmpty()) return true
            if (next == token) return false
            token = next
            pages += 1
        }
        return false
    }

    private suspend fun postHistory(metric: String, points: List<VitalPoint>): Int {
        if (points.isEmpty()) return 0
        val ordered = linkedMapOf<Pair<String, Instant>, VitalPoint>()
        for (point in points.sortedBy { it.recordedAt }) {
            ordered[point.metricType to point.recordedAt] = point
        }
        val collapsed = ordered.values.toList()
        var sent = 0
        var index = 0
        while (index < collapsed.size) {
            val chunk = collapsed.subList(index, minOf(index + POST_CHUNK, collapsed.size))
            sent += post(chunk, history = true)
            GatewayStore.setHistoryCursor(context, metric, chunk.last().recordedAt)
            index += chunk.size
        }
        return sent
    }

    private fun historyStart(metric: String, resume: Boolean, end: Instant): Instant {
        val oldest = end.atZone(ZoneOffset.UTC).minusYears(10).toInstant()
        if (!resume) return oldest
        val stored = GatewayStore.historyCursor(context, metric) ?: return oldest
        return if (stored.isAfter(oldest)) stored else oldest
    }

    private fun cursorOr(now: Instant, metric: String, hours: Long): Instant {
        val stored = GatewayStore.cursor(context, metric)
        val window = now.minus(hours, ChronoUnit.HOURS)
        return if (stored.isAfter(window)) stored else window
    }

    suspend fun postSamsungOxygen(records: List<SamsungOxygenRecord>, destination: SyncDestination): Int {
        val (code, body) = postJson(
            destination, "/api/v1/ingest/samsung-oxygen", encodeSamsungOxygenRecords(records), history = true,
        )
        if (code == 404) throw SamsungOxygenRouteUnavailable()
        if (code !in 200..299) throw IOException("Samsung oxygen upload failed (HTTP $code).")
        val reply = JSONObject(body)
        if (!reply.optBoolean("reconciled")) throw IOException("Server did not confirm Samsung oxygen sync.")
        return reply.getInt("ingested_count")
    }

    suspend fun postLegacySamsungOxygen(points: List<VitalPoint>, destination: SyncDestination): Int =
        points.distinctBy { it.recordedAt }.chunked(POST_CHUNK)
            .sumOf { post(it, history = true, destination = destination) }

    private suspend fun post(
        points: List<VitalPoint>,
        history: Boolean = false,
        destination: SyncDestination = GatewayStore.syncDestination(context),
    ): Int {
        val path = if (history) "/api/v1/ingest/s26-batch?history=true" else "/api/v1/ingest/s26-batch"
        val (code, body) = postJson(destination, path, encodeVitalBatch(points, GatewayStore.SOURCE), history)
        if (code !in 200..299) error("Server returned $code $body")
        if (history && !Regex(""""history"\s*:\s*true""").containsMatchIn(body)) {
            error("The server cannot store a backfill yet. Deploy this update, then try again.")
        }
        return Regex(""""ingested_count"\s*:\s*(\d+)""").find(body)?.groupValues?.get(1)?.toInt()
            ?: points.size
    }

    private suspend fun postJson(
        destination: SyncDestination, path: String, payload: String, history: Boolean,
    ): Pair<Int, String> = withContext(Dispatchers.IO) {
        val connection = (URL("${destination.base}$path").openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            connectTimeout = 20_000
            readTimeout = if (history) 60_000 else 20_000
            doOutput = true
            setRequestProperty("Content-Type", "application/json")
            if (destination.token.isNotEmpty()) {
                setRequestProperty("Authorization", "Bearer ${destination.token}")
            }
        }
        try {
            OutputStreamWriter(connection.outputStream).use { writer ->
                writer.write(payload)
            }
            val code = connection.responseCode
            val stream = if (code in 200..299) connection.inputStream else connection.errorStream
            val body = stream?.bufferedReader()?.use(BufferedReader::readText).orEmpty()
            code to body
        } finally {
            connection.disconnect()
        }
    }

    private data class HeartRead(
        val points: List<VitalPoint>,
        val markCaughtUp: Boolean,
    )

    companion object {
        const val TAG: String = "BodyLanguage"
        const val HEART_CATCHUP: String = "heart_rate_catchup_v3"
        const val POST_CHUNK: Int = 400
        private val SAMSUNG_HEALTH = DataOrigin("com.sec.android.app.shealth")
        private const val SAMSUNG_DAILY = "samsung_health_daily"
        private const val CONNECT_DAILY = "health_connect_daily"
        private const val WATCH_DAILY = "wear_os_daily"
        val BLOOD_PRESSURE_PERMISSION: String =
            HealthPermission.getReadPermission(BloodPressureRecord::class)
        val GLUCOSE_PERMISSION: String =
            HealthPermission.getReadPermission(BloodGlucoseRecord::class)
        val SPO2_PERMISSION: String =
            HealthPermission.getReadPermission(OxygenSaturationRecord::class)
        val SKIN_PERMISSION: String =
            HealthPermission.getReadPermission(SkinTemperatureRecord::class)
        val BODY_TEMP_PERMISSION: String =
            HealthPermission.getReadPermission(BodyTemperatureRecord::class)
        val RESTING_HR_PERMISSION: String =
            HealthPermission.getReadPermission(RestingHeartRateRecord::class)
        val READ_PERMISSIONS: Set<String> = setOf(
            HealthPermission.getReadPermission(HeartRateRecord::class),
            HealthPermission.getReadPermission(StepsRecord::class),
        )
        val OPTIONAL_PERMISSIONS: Set<String> = setOf(
            SPO2_PERMISSION,
            SKIN_PERMISSION,
            BODY_TEMP_PERMISSION,
            RESTING_HR_PERMISSION,
            HealthPermission.PERMISSION_READ_HEALTH_DATA_HISTORY,
        )
    }
}

internal class SamsungOxygenRouteUnavailable : IOException()
