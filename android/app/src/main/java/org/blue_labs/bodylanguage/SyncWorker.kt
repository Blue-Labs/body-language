package org.blue_labs.bodylanguage

import android.content.Context
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import androidx.work.workDataOf
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CancellationException

private const val PERIODIC_SYNC = "bodylanguage-health-sync"
private const val FOLLOW_UP_SYNC = "bodylanguage-health-sync-followup"

private fun syncConstraints(): Constraints =
    Constraints.Builder()
        .setRequiredNetworkType(NetworkType.CONNECTED)
        .build()

private fun followUpRequest() =
    OneTimeWorkRequestBuilder<SyncWorker>()
        .setInitialDelay(15, TimeUnit.MINUTES)
        .setConstraints(syncConstraints())
        .setInputData(workDataOf("follow_up" to true))
        .build()

internal fun scheduleHealthSync(context: Context) {
    val manager = WorkManager.getInstance(context)
    manager.enqueueUniquePeriodicWork(
        PERIODIC_SYNC,
        ExistingPeriodicWorkPolicy.KEEP,
        PeriodicWorkRequestBuilder<SyncWorker>(15, TimeUnit.MINUTES)
            .setConstraints(syncConstraints())
            .build(),
    )
    manager.enqueueUniqueWork(
        FOLLOW_UP_SYNC,
        ExistingWorkPolicy.KEEP,
        followUpRequest(),
    )
}

internal class SyncWorker(
    context: Context,
    params: WorkerParameters,
) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        try {
            HealthSync(applicationContext).sync()
        } catch (error: CancellationException) {
            throw error
        } catch (error: IOException) {
            return Result.retry()
        } catch (error: Exception) {
            return Result.failure()
        }
        if (inputData.getBoolean("follow_up", false)) {
            WorkManager.getInstance(applicationContext).enqueueUniqueWork(
                FOLLOW_UP_SYNC,
                ExistingWorkPolicy.APPEND_OR_REPLACE,
                followUpRequest(),
            )
        }
        return Result.success()
    }
}
