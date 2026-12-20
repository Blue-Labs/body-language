package org.blue_labs.bodylanguage

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.util.Log
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

internal class HealthSyncService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private var job: Job? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val notice = notification()
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(NOTIFICATION_ID, notice, foregroundType())
        } else {
            startForeground(NOTIFICATION_ID, notice)
        }
        if (job?.isActive != true) {
            job = scope.launch {
                while (isActive) {
                    try {
                        HealthSync(applicationContext).sync()
                    } catch (error: CancellationException) {
                        throw error
                    } catch (_: Exception) {
                    }
                    delay(INTERVAL_MS)
                }
            }
        }
        return START_STICKY
    }

    override fun onDestroy() {
        job?.cancel()
        super.onDestroy()
    }

    private fun notification(): Notification {
        val manager = getSystemService(NotificationManager::class.java)
        if (Build.VERSION.SDK_INT >= 26) {
            manager.createNotificationChannel(
                NotificationChannel(CHANNEL, "Health sync", NotificationManager.IMPORTANCE_MIN),
            )
        }
        return Notification.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_sync)
            .setContentTitle("Copying health data")
            .setContentText("Checking Health Connect every minute")
            .setOngoing(true)
            .build()
    }

    private fun foregroundType(): Int {
        return if (Build.VERSION.SDK_INT >= 34) {
            ServiceInfo.FOREGROUND_SERVICE_TYPE_HEALTH
        } else {
            0
        }
    }

    companion object {
        private const val CHANNEL = "health-sync"
        private const val NOTIFICATION_ID = 7
        private const val INTERVAL_MS = 60_000L

        fun start(context: Context) {
            val allowed = context.checkSelfPermission("android.permission.health.READ_HEART_RATE")
            if (allowed != PackageManager.PERMISSION_GRANTED) return
            val intent = Intent(context, HealthSyncService::class.java)
            try {
                if (Build.VERSION.SDK_INT >= 26) {
                    context.startForegroundService(intent)
                } else {
                    context.startService(intent)
                }
            } catch (error: Exception) {
                Log.w("BodyLanguage", "foreground health sync could not start", error)
            }
        }
    }
}
