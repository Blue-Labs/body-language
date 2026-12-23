package org.blue_labs.bodylanguage

import android.app.Activity
import android.content.Context
import java.time.Instant

@Suppress("UNUSED_PARAMETER")
internal object SamsungOxygen {
    const val included = false
    fun available(context: Context): Boolean = false
    suspend fun requestPermission(activity: Activity): Boolean = false
    fun resolution(activity: Activity, error: Exception): (() -> Unit)? = null
    suspend fun read(
        context: Context, since: Instant, until: Instant,
        consume: suspend (List<SamsungOxygenRecord>) -> Unit,
    ): Boolean = false

    suspend fun readChanges(
        context: Context, since: Instant, until: Instant,
        consume: suspend (List<SamsungOxygenRecord>) -> Unit,
    ): Boolean = false
}
