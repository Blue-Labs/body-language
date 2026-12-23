package org.blue_labs.bodylanguage

import android.content.Context
import android.util.Log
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
private const val SAMSUNG_OXYGEN_SYNC = "bodylanguage-samsung-oxygen-sync"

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
    if (SamsungOxygen.included) {
        manager.enqueueUniquePeriodicWork(
            SAMSUNG_OXYGEN_SYNC,
            ExistingPeriodicWorkPolicy.KEEP,
            PeriodicWorkRequestBuilder<SamsungOxygenWorker>(15, TimeUnit.MINUTES)
                .setConstraints(syncConstraints())
                .build(),
        )
    } else {
        manager.cancelUniqueWork(SAMSUNG_OXYGEN_SYNC)
    }
}

internal class SamsungOxygenWorker(context: Context, params: WorkerParameters) :
    CoroutineWorker(context, params) {
    override suspend fun doWork(): Result = try {
        SamsungOxygenSync(applicationContext).sync(force = false)
        Result.success()
    } catch (error: CancellationException) {
        throw error
    } catch (error: IOException) {
        Log.w(HealthSync.TAG, "Samsung oxygen upload will retry")
        Result.retry()
    } catch (error: Exception) {
        Log.w(HealthSync.TAG, "Samsung oxygen sync unavailable: ${error.javaClass.simpleName}")
        Result.failure()
    }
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
