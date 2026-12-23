package org.blue_labs.bodylanguage

import android.Manifest
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.core.app.ActivityCompat
import androidx.lifecycle.lifecycleScope
import kotlin.math.min
import kotlinx.coroutines.launch

class WearMainActivity : ComponentActivity() {
    private lateinit var badgeView: TextView
    private lateinit var detailsView: TextView
    private lateinit var actionButton: Button
    private var promptedThisSession = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val dm = resources.displayMetrics
        val diameter = min(dm.widthPixels, dm.heightPixels)
        // Inscribed square of a circle needs ~14.65% inset; 16% keeps all text comfortably inside the round bezel.
        val roundInset = (diameter * 0.16f).toInt()
        val dp = { value: Float ->
            TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, value, dm).toInt()
        }

        val titleView = TextView(this).apply {
            text = "Body Language"
            gravity = Gravity.CENTER
            setTextColor(Color.parseColor("#5CE1E6"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
            setTypeface(typeface, Typeface.BOLD)
        }

        badgeView = TextView(this).apply {
            text = "Checking sensors…"
            gravity = Gravity.CENTER
            setTextColor(Color.parseColor("#4ADE80"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
            setTypeface(typeface, Typeface.BOLD)
            setPadding(0, dp(4f), 0, dp(4f))
        }

        detailsView = TextView(this).apply {
            gravity = Gravity.CENTER
            setTextColor(Color.parseColor("#E2E8F0"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
            setLineSpacing(dp(2f).toFloat(), 1.05f)
        }

        actionButton = Button(this).apply {
            text = "App Permissions"
            isAllCaps = false
            setTextColor(Color.parseColor("#0F172A"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            setTypeface(typeface, Typeface.BOLD)
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(18f).toFloat()
                setColor(Color.parseColor("#38BDF8"))
            }
            setPadding(dp(14f), dp(6f), dp(14f), dp(6f))
            setOnClickListener {
                openPermissionOrSettings()
            }
        }

        val container = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setPadding(roundInset, roundInset, roundInset, roundInset)
            addView(titleView)
            addView(badgeView)
            addView(detailsView)
            addView(
                actionButton,
                LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                ).apply {
                    topMargin = dp(8f)
                },
            )
        }

        val scroll = ScrollView(this).apply {
            isFillViewport = true
            setBackgroundColor(Color.BLACK)
            addView(container)
        }
        setContentView(scroll)
    }

    override fun onResume() {
        super.onResume()
        refreshAndRegister(autoPrompt = !promptedThisSession)
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<String>,
        grantResults: IntArray,
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == REQUEST_FOREGROUND_PERMS && !hasBackgroundPermission(this)) {
            requestBackgroundPermissions()
        } else {
            refreshAndRegister(autoPrompt = false)
        }
    }

    private fun refreshAndRegister(autoPrompt: Boolean) {
        val stepsOk = hasStepsPermission(this)
        val hrOk = hasHeartRatePermission(this)
        val bgOk = hasBackgroundPermission(this)

        renderStatus(stepsOk = stepsOk, hrOk = hrOk, bgOk = bgOk, active = null)

        if (autoPrompt && (!stepsOk || !hrOk || !bgOk)) {
            promptedThisSession = true
            if (!stepsOk || !hrOk) {
                requestForegroundPermissions()
                return
            }
            requestBackgroundPermissions()
            return
        }

        lifecycleScope.launch {
            try {
                val active = registerStepMonitoring(this@WearMainActivity)
                renderStatus(
                    stepsOk = hasStepsPermission(this@WearMainActivity),
                    hrOk = hasHeartRatePermission(this@WearMainActivity),
                    bgOk = hasBackgroundPermission(this@WearMainActivity),
                    active = active,
                )
            } catch (error: Exception) {
                badgeView.text = "! Listener Error"
                badgeView.setTextColor(Color.parseColor("#F87171"))
                detailsView.text = error.message ?: "Could not register watch listener."
                actionButton.visibility = View.VISIBLE
            }
        }
    }

    private fun renderStatus(
        stepsOk: Boolean,
        hrOk: Boolean,
        bgOk: Boolean,
        active: List<String>?,
    ) {
        val allGranted = stepsOk && hrOk && bgOk
        if (allGranted) {
            badgeView.text = "✓ SYNC ACTIVE"
            badgeView.setTextColor(Color.parseColor("#4ADE80"))
            val streams = active.orEmpty().ifEmpty { listOf("steps", "heart rate") }
            val streamLabel = streams.joinToString(" + ")
                .replace("heart rate", "heart\u00a0rate")
                .replaceFirstChar { it.titlecase() }
            detailsView.text = buildString {
                appendLine("Sending to phone")
                appendLine(streamLabel)
                appendLine("Steps: ✓  HR: ✓  BG: ✓")
            }.trim()
            actionButton.visibility = View.GONE
        } else {
            badgeView.text = "! PERMISSIONS NEEDED"
            badgeView.setTextColor(Color.parseColor("#FBBF24"))
            detailsView.text = buildString {
                appendLine("Steps: ${if (stepsOk) "✓ Allowed" else "✗ Missing"}")
                appendLine("Heart Rate: ${if (hrOk) "✓ Allowed" else "✗ Missing"}")
                appendLine("Background: ${if (bgOk) "✓ Allowed" else "✗ Missing"}")
            }.trim()
            actionButton.visibility = View.VISIBLE
        }
    }

    private fun requestForegroundPermissions() {
        val perms = mutableListOf<String>()
        if (!hasStepsPermission(this)) {
            perms += Manifest.permission.ACTIVITY_RECOGNITION
        }
        if (!hasHeartRatePermission(this)) {
            perms += PERM_READ_HEART_RATE
            perms += Manifest.permission.BODY_SENSORS
        }
        if (perms.isNotEmpty()) {
            ActivityCompat.requestPermissions(this, perms.toTypedArray(), REQUEST_FOREGROUND_PERMS)
        }
    }

    private fun requestBackgroundPermissions() {
        val perms = mutableListOf<String>()
        if (!hasBackgroundPermission(this)) {
            perms += PERM_READ_BG
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                perms += Manifest.permission.BODY_SENSORS_BACKGROUND
            }
        }
        if (perms.isNotEmpty()) {
            ActivityCompat.requestPermissions(this, perms.toTypedArray(), REQUEST_BG_SENSORS)
        }
    }

    private fun openPermissionOrSettings() {
        val settingsIntent = Intent(
            Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
            Uri.fromParts("package", packageName, null),
        )
        runCatching { startActivity(settingsIntent) }
    }

    companion object {
        private const val REQUEST_FOREGROUND_PERMS = 4
        private const val REQUEST_BG_SENSORS = 5
    }
}
