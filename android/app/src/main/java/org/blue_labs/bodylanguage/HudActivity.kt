package org.blue_labs.bodylanguage

import android.Manifest
import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.Intent
import android.content.pm.ApplicationInfo
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Bundle
import android.provider.MediaStore
import android.util.Log
import android.view.View
import android.webkit.ConsoleMessage
import android.webkit.CookieManager
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.ProgressBar
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import java.io.File

internal class HudActivity : AppCompatActivity() {
    private lateinit var webView: WebView
    private lateinit var progress: ProgressBar
    private var filePathCallback: ValueCallback<Array<Uri>>? = null
    private var cameraPhotoUri: Uri? = null
    private var pendingChooserParams: WebChromeClient.FileChooserParams? = null

    private val cameraPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        val params = pendingChooserParams
        pendingChooserParams = null
        if (granted) {
            launchCameraCapture()
        } else if (params != null) {
            launchGalleryChooser(params)
        } else {
            finishFileChooser(null)
        }
    }

    private val fileChooserLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult(),
    ) { result ->
        val parsed = WebChromeClient.FileChooserParams.parseResult(result.resultCode, result.data)
        val captured = cameraPhotoUri
        cameraPhotoUri = null
        val uris = when {
            parsed != null && parsed.isNotEmpty() -> parsed
            result.resultCode == RESULT_OK && captured != null && uriHasBytes(captured) -> arrayOf(captured)
            else -> null
        }
        Log.i(TAG, "file chooser result code=${result.resultCode} uris=${uris?.size ?: 0}")
        finishFileChooser(uris)
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_hud)
        webView = findViewById(R.id.hud_webview)
        progress = findViewById(R.id.hud_progress)
        cameraPhotoUri = savedInstanceState?.getString(STATE_CAMERA_URI)?.let(Uri::parse)
        if (applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE != 0) {
            WebView.setWebContentsDebuggingEnabled(true)
        }
        CookieManager.getInstance().setAcceptCookie(true)
        CookieManager.getInstance().setAcceptThirdPartyCookies(webView, true)
        webView.settings.javaScriptEnabled = true
        webView.settings.domStorageEnabled = true
        webView.settings.allowFileAccess = true
        webView.settings.allowContentAccess = true
        webView.settings.userAgentString = webView.settings.userAgentString
            .replace("; wv", "")
            .replace("Version/4.0 ", "")
        webView.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(
                view: WebView,
                request: WebResourceRequest,
            ): Boolean {
                val scheme = request.url.scheme
                return scheme != "https"
            }
        }
        webView.webChromeClient = object : WebChromeClient() {
            override fun onProgressChanged(view: WebView, newProgress: Int) {
                progress.progress = newProgress
                progress.visibility = if (newProgress in 1..99) View.VISIBLE else View.GONE
            }

            override fun onConsoleMessage(consoleMessage: ConsoleMessage): Boolean {
                Log.d(TAG, "js ${consoleMessage.messageLevel()} ${consoleMessage.message()}")
                return true
            }

            override fun onShowFileChooser(
                webView: WebView,
                filePathCallback: ValueCallback<Array<Uri>>,
                fileChooserParams: FileChooserParams,
            ): Boolean {
                Log.i(
                    TAG,
                    "onShowFileChooser capture=${fileChooserParams.isCaptureEnabled} " +
                        "accept=${fileChooserParams.acceptTypes?.joinToString()}",
                )
                finishFileChooser(null)
                this@HudActivity.filePathCallback = filePathCallback
                pendingChooserParams = fileChooserParams
                if (fileChooserParams.isCaptureEnabled && hasCamera()) {
                    requestCameraThenCapture()
                } else {
                    launchGalleryChooser(fileChooserParams)
                }
                return true
            }
        }
        findViewById<Button>(R.id.hud_back).setOnClickListener {
            if (webView.canGoBack()) {
                webView.goBack()
            } else {
                finish()
            }
        }
        findViewById<Button>(R.id.hud_close).setOnClickListener { finish() }
        onBackPressedDispatcher.addCallback(
            this,
            object : OnBackPressedCallback(true) {
                override fun handleOnBackPressed() {
                    if (webView.canGoBack()) {
                        webView.goBack()
                    } else {
                        finish()
                    }
                }
            },
        )
        val saved = savedInstanceState
        if (saved != null) {
            webView.restoreState(saved)
        } else {
            webView.loadUrl(hudUrl())
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        webView.saveState(outState)
        cameraPhotoUri?.let { outState.putString(STATE_CAMERA_URI, it.toString()) }
    }

    override fun onDestroy() {
        finishFileChooser(null)
        webView.destroy()
        super.onDestroy()
    }

    private fun requestCameraThenCapture() {
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) ==
            PackageManager.PERMISSION_GRANTED
        ) {
            launchCameraCapture()
            return
        }
        cameraPermissionLauncher.launch(Manifest.permission.CAMERA)
    }

    private fun launchCameraCapture() {
        val photoFile = File(File(cacheDir, MEAL_PHOTO_DIR).apply { mkdirs() }, "capture.jpg")
        if (photoFile.exists()) {
            photoFile.delete()
        }
        photoFile.createNewFile()
        val uri = FileProvider.getUriForFile(this, "$packageName.fileprovider", photoFile)
        cameraPhotoUri = uri
        val capture = Intent(MediaStore.ACTION_IMAGE_CAPTURE).apply {
            putExtra(MediaStore.EXTRA_OUTPUT, uri)
            clipData = ClipData.newUri(contentResolver, "Meal photo", uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION)
        }
        val targets = packageManager.queryIntentActivities(capture, PackageManager.MATCH_DEFAULT_ONLY)
        if (targets.isEmpty()) {
            Log.w(TAG, "no camera activity; falling back to gallery")
            launchGalleryChooser(pendingChooserParams)
            return
        }
        val grantFlags = Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION
        for (info in targets) {
            grantUriPermission(info.activityInfo.packageName, uri, grantFlags)
        }
        val launch = if (targets.size == 1) {
            capture.setPackage(targets[0].activityInfo.packageName)
            capture
        } else {
            Intent.createChooser(capture, "Take photo")
        }
        if (!launchChooserIntent(launch)) {
            launchGalleryChooser(pendingChooserParams)
            return
        }
        pendingChooserParams = null
    }

    private fun launchGalleryChooser(params: WebChromeClient.FileChooserParams?) {
        pendingChooserParams = null
        cameraPhotoUri = null
        val intent = try {
            params?.createIntent()
        } catch (err: Exception) {
            Log.w(TAG, "createIntent failed", err)
            null
        } ?: Intent(Intent.ACTION_GET_CONTENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            type = "image/*"
        }
        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        if (!launchChooserIntent(intent)) {
            val fallback = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
                addCategory(Intent.CATEGORY_OPENABLE)
                type = "image/*"
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            if (!launchChooserIntent(fallback)) {
                finishFileChooser(null)
            }
        }
    }

    private fun launchChooserIntent(intent: Intent): Boolean {
        return try {
            fileChooserLauncher.launch(intent)
            true
        } catch (err: ActivityNotFoundException) {
            Log.w(TAG, "chooser activity missing for ${intent.action}", err)
            cameraPhotoUri = null
            false
        } catch (err: Exception) {
            Log.w(TAG, "chooser launch failed for ${intent.action}", err)
            cameraPhotoUri = null
            false
        }
    }

    private fun finishFileChooser(uris: Array<Uri>?) {
        filePathCallback?.onReceiveValue(uris)
        filePathCallback = null
    }

    private fun uriHasBytes(uri: Uri): Boolean {
        return try {
            contentResolver.openInputStream(uri)?.use { stream -> stream.read() != -1 } == true
        } catch (_: Exception) {
            false
        }
    }

    private fun hasCamera(): Boolean {
        return packageManager.hasSystemFeature(PackageManager.FEATURE_CAMERA_ANY)
    }

    private fun hudUrl(): String {
        val base = GatewayStore.serverBase(this).trim().trimEnd('/')
        return if (base.startsWith("https://")) base else getString(R.string.hud_url)
    }

    companion object {
        private const val TAG = "BodyLanguageHud"
        private const val STATE_CAMERA_URI = "camera_photo_uri"
        private const val MEAL_PHOTO_DIR = "meal_photos"
    }
}
