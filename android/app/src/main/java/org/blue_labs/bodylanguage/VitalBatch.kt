package org.blue_labs.bodylanguage

import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant

internal data class OxygenInterval(
    val start: Instant,
    val end: Instant,
    val minimum: Double,
    val maximum: Double,
)

internal data class VitalPoint(
    val metricType: String,
    val value: Double,
    val unit: String,
    val recordedAt: Instant,
    val source: String? = null,
    val trendArrow: String? = null,
    val rateOfChange: Double? = null,
    val oxygenInterval: OxygenInterval? = null,
)

internal fun encodeVitalBatch(points: List<VitalPoint>, source: String): String {
    val array = JSONArray()
    for (point in points) {
        val row = JSONObject()
            .put("metric_type", point.metricType)
            .put("value", point.value)
            .put("unit", point.unit)
            .put("recorded_at", point.recordedAt.toString())
            .put("source", point.source ?: source)
        if (point.trendArrow != null) {
            row.put("trend_arrow", point.trendArrow)
        }
        if (point.rateOfChange != null) {
            row.put("rate_of_change", point.rateOfChange)
        }
        point.oxygenInterval?.let { interval ->
            row.put(
                "oxygen_interval",
                JSONObject()
                    .put("start", interval.start.toString())
                    .put("end", interval.end.toString())
                    .put("minimum", interval.minimum)
                    .put("maximum", interval.maximum),
            )
        }
        array.put(row)
    }
    return array.toString()
}

internal fun spo2Percent(raw: Double): Double =
    if (raw in 0.0..1.0) raw * 100.0 else raw
