package org.blue_labs.bodylanguage

import android.app.Application

internal class BodyLanguageApp : Application() {
    override fun onCreate() {
        super.onCreate()
        scheduleHealthSync(this)
        HealthSyncService.start(this)
    }
}
