package org.blue_labs.bodylanguage

import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.TextView
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.PermissionController
import androidx.health.connect.client.permission.HealthPermission
import androidx.lifecycle.lifecycleScope
import com.google.android.gms.tasks.Tasks
import com.google.android.gms.wearable.Wearable
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

internal class MainActivity : AppCompatActivity() {
    private var backfillJob: Job? = null
    private var syncJob: Job? = null
    private var samsungOxygenJob: Job? = null
    private val permissionLauncher = registerForActivityResult(
        PermissionController.createRequestPermissionResultContract(),
    ) { granted ->
        render(granted)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        val server = findViewById<EditText>(R.id.server)
        val ingestToken = findViewById<EditText>(R.id.ingest_token)
        server.setText(GatewayStore.serverBase(this))
        ingestToken.setText(GatewayStore.ingestToken(this))
        findViewById<Button>(R.id.save_server).setOnClickListener {
            val entered = server.text.toString().trim().trimEnd('/')
            if (!entered.startsWith("https://")) {
                status("The server address has to start with https://")
                return@setOnClickListener
            }
            GatewayStore.setSyncDestination(this, entered, ingestToken.text.toString())
            status("Server saved. $entered")
        }
        findViewById<Button>(R.id.allow).setOnClickListener {
            permissionLauncher.launch(REQUESTED_PERMISSIONS)
        }
        findViewById<Button>(R.id.sync).setOnClickListener {
            startSync()
        }
        findViewById<Button>(R.id.samsung_oxygen).apply {
            visibility = if (SamsungOxygen.included) View.VISIBLE else View.GONE
            setOnClickListener { importSamsungOxygen() }
        }
        findViewById<Button>(R.id.backfill).setOnClickListener {
            startBackfill(forceFull = !GatewayStore.historyRunning(this))
        }
        findViewById<Button>(R.id.ping_watch).setOnClickListener {
            sendWatchCommand("sync_status", openPhoneWearable = false)
        }
        findViewById<Button>(R.id.watch_permissions).setOnClickListener {
            sendWatchCommand("open_permissions", openPhoneWearable = true)
        }
        findViewById<Button>(R.id.open_hud).setOnClickListener {
            startActivity(Intent(this, HudActivity::class.java))
        }
        findViewById<Button>(R.id.privacy).setOnClickListener {
            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(getString(R.string.privacy_url))))
        }
        if (packageManager.getLaunchIntentForPackage("com.samsung.android.app.watchmanager") == null) {
            findViewById<Button>(R.id.watch_permissions).visibility = android.view.View.GONE
        }
    }

    override fun onResume() {
        super.onResume()
        renderWatchStatus()
        sendWatchCommand("sync_status", openPhoneWearable = false, quiet = true)
        if (backfillJob?.isActive == true) return
        if (GatewayStore.historyRunning(this)) {
            startBackfill(forceFull = false)
            return
        }
        lifecycleScope.launch {
            val availability = HealthConnectClient.getSdkStatus(this@MainActivity)
            if (availability != HealthConnectClient.SDK_AVAILABLE) {
                status("Health Connect is not ready on this phone (status $availability).")
                return@launch
            }
            val granted = HealthConnectClient.getOrCreate(this@MainActivity)
                .permissionController
                .getGrantedPermissions()
            render(granted)
            if (HealthSync.READ_PERMISSIONS.all { it in granted }) {
                promptBatteryOnce()
                HealthSyncService.start(this@MainActivity)
                startSync()
            }
        }
    }

    private fun startSync() {
        if (syncJob?.isActive == true || backfillJob?.isActive == true) return
        status("Syncing…")
        syncJob = lifecycleScope.launch {
            try {
                val summary = HealthSync(this@MainActivity).sync()
                status(summaryText(summary))
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                status(error.message ?: "Sync failed")
            }
        }
    }

    private fun importSamsungOxygen() {
        if (samsungOxygenJob?.isActive == true) return
        samsungOxygenJob = lifecycleScope.launch {
            try {
                if (!SamsungOxygen.requestPermission(this@MainActivity)) {
                    status("Allow Samsung Health blood oxygen read access to import the sleep series.")
                    return@launch
                }
                status("Importing Samsung Health sleep oxygen…")
                val count = SamsungOxygenSync(applicationContext).sync(force = true)
                status(when (count) {
                    null -> "Samsung Health blood oxygen access is off."
                    0 -> "No new Samsung Health sleep oxygen intervals to import."
                    else -> "Synced $count Samsung Health sleep oxygen intervals."
                })
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                val resolve = SamsungOxygen.resolution(this@MainActivity, error)
                if (resolve == null) {
                    status(error.message ?: "Samsung Health sleep oxygen import failed.")
                } else {
                    status("Samsung Health needs attention before it can share sleep oxygen.")
                    AlertDialog.Builder(this@MainActivity)
                        .setMessage("Open Samsung Health setup to fix this, then retry the import.")
                        .setNegativeButton(android.R.string.cancel, null)
                        .setPositiveButton(android.R.string.ok) { _, _ ->
                            runCatching { resolve() }.onFailure {
                                status("Open Samsung Health and check that it is installed, enabled, and up to date.")
                            }
                        }.show()
                }
            }
        }
    }

    private fun promptBatteryOnce() {
        val power = getSystemService(PowerManager::class.java) ?: return
        if (power.isIgnoringBatteryOptimizations(packageName)) return
        if (GatewayStore.flag(this, BATTERY_PROMPTED)) return
        GatewayStore.setFlag(this, BATTERY_PROMPTED, true)
        val intent = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS)
            .setData(Uri.parse("package:$packageName"))
        runCatching { startActivity(intent) }
    }

    private fun batteryHint(): String {
        val power = getSystemService(PowerManager::class.java) ?: return ""
        if (power.isIgnoringBatteryOptimizations(packageName)) return ""
        return " Allow unrestricted battery use so heart rate keeps syncing while the phone is idle."
    }

    private fun startBackfill(forceFull: Boolean) {
        if (backfillJob?.isActive == true) return
        status(if (forceFull) "Reading Health Connect history…" else "Resuming backfill…")
        backfillJob = lifecycleScope.launch {
            try {
                val summary = HealthSync(this@MainActivity).backfill(resume = !forceFull) { line ->
                    status(line)
                }
                status("Backfill finished. ${summary.describe()}")
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                status(error.message ?: "Backfill failed. Tap again to resume.")
            }
        }
    }

    private fun render(granted: Set<String>) {
        val reads = HealthSync.READ_PERMISSIONS.all { it in granted }
        val glucose = HealthSync.GLUCOSE_PERMISSION in granted
        val pressure = HealthSync.BLOOD_PRESSURE_PERMISSION in granted
        val background = HealthPermission.PERMISSION_READ_HEALTH_DATA_IN_BACKGROUND in granted
        val detail = when {
            !reads -> missingReadHint()
            !glucose -> "Allow blood glucose. In the Dexcom G7 app, open Connections, then Health Connect, and allow glucose."
            !pressure -> "Allow blood pressure. In Health Connect, open BodyLanguage and turn on blood pressure."
            !background -> "Reads are allowed. Background sync still needs the Health Connect background permission. You can sync now while this screen is open."
            else -> "Health Connect is allowed. Heart rate and steps are copied about once a minute, and again whenever you open this screen." + batteryHint()
        }
        status(detail)
    }

    private fun status(text: String) {
        findViewById<TextView>(R.id.status).text = text
        renderWatchStatus()
    }

    private fun renderWatchStatus() {
        findViewById<TextView>(R.id.watch_status)?.text = GatewayStore.watchStatusSummary(this)
    }

    private fun sendWatchCommand(command: String, openPhoneWearable: Boolean, quiet: Boolean = false) {
        lifecycleScope.launch {
            try {
                val nodes = withContext(Dispatchers.IO) {
                    Tasks.await(Wearable.getNodeClient(this@MainActivity).connectedNodes)
                }
                if (nodes.isEmpty()) {
                    if (!quiet) {
                        findViewById<TextView>(R.id.watch_status)?.text =
                            if (isSamsungPhone()) {
                                "Watch not connected over Bluetooth/Wi-Fi. Open Galaxy Wearable to check watch connection."
                            } else {
                                "Watch not connected over Bluetooth/Wi-Fi. Pixel Watch data still arrives through Google Health and Health Connect."
                            }
                    }
                } else {
                    val msgClient = Wearable.getMessageClient(this@MainActivity)
                    withContext(Dispatchers.IO) {
                        for (node in nodes) {
                            Tasks.await(
                                msgClient.sendMessage(
                                    node.id,
                                    "/watch_command",
                                    command.toByteArray(Charsets.UTF_8),
                                ),
                            )
                        }
                    }
                    if (!quiet) {
                        findViewById<TextView>(R.id.watch_status)?.text =
                            "Sent '$command' to ${nodes.joinToString { it.displayName }}…"
                    }
                    delay(1200)
                    renderWatchStatus()
                }
            } catch (error: Exception) {
                if (!quiet) {
                    findViewById<TextView>(R.id.watch_status)?.text =
                        error.message ?: "Could not reach watch."
                }
            }
            if (openPhoneWearable) {
                val launch = packageManager.getLaunchIntentForPackage("com.samsung.android.app.watchmanager")
                if (launch != null) {
                    runCatching { startActivity(launch) }
                }
            }
        }
    }

    private fun summaryText(summary: SyncSummary): String {
        if (summary.ingested == 0) {
            return if (isSamsungPhone()) {
                "Nothing new in Health Connect. In Samsung Health, turn on sharing heart rate, oxygen, steps, and skin temperature to Health Connect."
            } else {
                "Nothing new in Health Connect. In Google Health, open Connections, Partner apps, Health Connect, and allow writing heart rate, steps, and skin temperature."
            }
        }
        val parts = mutableListOf("Sent ${summary.ingested}")
        summary.heartRateBpm?.let { parts += "$it bpm" }
        summary.spo2Percent?.let { parts += "${it.toInt()}% SpO2" }
        summary.steps?.let { parts += "$it steps" }
        summary.glucoseMgDl?.let { parts += "$it mg/dL" }
        summary.bloodPressure?.let { parts += "$it mmHg" }
        summary.skinTempC?.let { parts += String.format("%.1f C skin", it) }
        summary.bodyTempC?.let { parts += String.format("%.1f C body", it) }
        return parts.joinToString(" · ")
    }

    companion object {
        private const val BATTERY_PROMPTED = "battery_prompted"
        private val REQUESTED_PERMISSIONS = HealthSync.READ_PERMISSIONS +
            HealthSync.OPTIONAL_PERMISSIONS +
            HealthSync.GLUCOSE_PERMISSION +
            HealthSync.BLOOD_PRESSURE_PERMISSION +
            HealthPermission.PERMISSION_READ_HEALTH_DATA_IN_BACKGROUND
    }

    private fun isSamsungPhone(): Boolean =
        Build.MANUFACTURER.equals("samsung", ignoreCase = true)

    private fun missingReadHint(): String {
        return if (isSamsungPhone()) {
            "Allow heart rate and steps. In Samsung Health, turn on sharing those to Health Connect."
        } else {
            "Allow heart rate and steps. In Google Health, open Connections, Partner apps, Health Connect, and allow writing those readings."
        }
    }
}
