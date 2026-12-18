package com.syncore.siso

import android.Manifest
import android.annotation.SuppressLint
import android.app.Activity
import android.app.AlertDialog
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ShortcutInfo
import android.content.pm.ShortcutManager
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.Icon
import android.net.Uri
import android.net.http.SslError
import android.os.Build
import android.os.Bundle
import android.provider.MediaStore
import android.view.Gravity
import android.view.View
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.WindowManager
import android.webkit.CookieManager
import android.webkit.GeolocationPermissions
import android.webkit.JsPromptResult
import android.webkit.JsResult
import android.webkit.PermissionRequest
import android.webkit.SslErrorHandler
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.content.FileProvider
import java.io.File

/** 노트북 SISO 서버의 웹 화면을 앱처럼 보여 준다(고객·사장님·카운터는 빌드 flavor로 나뉨). */
class MainActivity : Activity() {
    companion object {
        const val EXTRA_RELOAD = "reload"
        private const val REQ_CAMERA_WEB = 11
        private const val REQ_LOCATION = 12
        private const val REQ_CAMERA_FILE = 13
        private const val REQ_FILE = 21
    }

    private lateinit var web: WebView
    private lateinit var errorView: LinearLayout
    private lateinit var errorText: TextView
    private var triedFallback = false
    private var askingSwitch = false

    // 대기 중인 권한·파일 요청
    private var pendingWebPermission: PermissionRequest? = null
    private var pendingGeo: Pair<String, GeolocationPermissions.Callback>? = null
    private var pendingFile: ValueCallback<Array<Uri>>? = null
    private var pendingFileParams: WebChromeClient.FileChooserParams? = null
    private var photoUri: Uri? = null

    // 인증서 확인 창이 떠 있는 동안 들어온 같은 서버 요청들
    private val sslWaiting = mutableListOf<SslErrorHandler>()
    private var sslDialogOpen = false

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (BuildConfig.DEBUG) WebView.setWebContentsDebuggingEnabled(true)
        if (BuildConfig.KIOSK) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)

        val root = FrameLayout(this)
        web = WebView(this)
        root.addView(web, FrameLayout.LayoutParams(-1, -1))
        errorView = buildErrorView()
        root.addView(errorView, FrameLayout.LayoutParams(-1, -1))
        setContentView(root)
        applyInsets(root)
        setupWebView()
        addShortcut()

        val linked = deepLinkServer(intent)
        if (linked != null) {
            applyDeepLink(linked)
        } else if (Server.base(this) == null) {
            startActivity(Intent(this, SetupActivity::class.java))
        } else if (savedInstanceState != null) {
            web.restoreState(savedInstanceState)
        } else loadStart()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        val linked = deepLinkServer(intent)
        if (linked != null) applyDeepLink(linked)
        else if (intent.getBooleanExtra(EXTRA_RELOAD, false)) loadStart()
    }

    // ── 설치 페이지 딥링크: siso-<역할>://setup?server=호스트:포트 ──
    private fun deepLinkServer(intent: Intent?): String? {
        val data = intent?.data ?: return null
        if (intent.action != Intent.ACTION_VIEW) return null
        if (data.scheme != "siso-${BuildConfig.ROLE}" || data.host != "setup") return null
        return Server.fromDeepLink(data.getQueryParameter("server"))
    }

    /** 주소만 저장한다. 인증서는 미리 믿지 않고, 첫 화면을 열 때 지문 확인 창에서 사용자가 고른다. */
    private fun applyDeepLink(base: String) {
        val current = Server.base(this)
        if (current == null || current == base) {
            Server.saveBase(this, base)
            loadStart()
            return
        }
        askingSwitch = true // 답하기 전에는 예전 주소를 열지 않는다(onResume)
        AlertDialog.Builder(this)
            .setTitle("이 서버로 바꿀까요?")
            .setMessage("지금: $current\n새 주소: $base")
            .setCancelable(false)
            .setPositiveButton("바꾸기") { _, _ -> askingSwitch = false; Server.saveBase(this, base); loadStart() }
            .setNegativeButton("그대로 두기") { _, _ -> askingSwitch = false; if (web.url == null) loadStart() }
            .show()
    }

    override fun onResume() {
        super.onResume()
        if (BuildConfig.KIOSK) hideSystemBars()
        // 설정 화면에서 주소를 저장하지 않고 돌아왔는데 아무것도 안 열려 있으면 다시 설정으로
        if (!askingSwitch && Server.base(this) != null && web.url == null && errorView.visibility != View.VISIBLE) loadStart()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus && BuildConfig.KIOSK) hideSystemBars()
    }

    override fun onPause() {
        super.onPause()
        CookieManager.getInstance().flush()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        web.saveState(outState)
    }

    // ── 화면 ─────────────────────────────────────────────
    private fun applyInsets(root: View) {
        if (Build.VERSION.SDK_INT < 30) return
        root.setOnApplyWindowInsetsListener { v, insets ->
            val bars = if (BuildConfig.KIOSK) insets.getInsets(WindowInsets.Type.displayCutout())
            else insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
            val ime = insets.getInsets(WindowInsets.Type.ime())
            v.setPadding(bars.left, bars.top, bars.right, maxOf(bars.bottom, ime.bottom))
            insets
        }
    }

    private fun hideSystemBars() {
        if (Build.VERSION.SDK_INT >= 30) {
            window.insetsController?.let {
                it.hide(WindowInsets.Type.systemBars())
                it.systemBarsBehavior = WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            }
        } else {
            @Suppress("DEPRECATION")
            window.decorView.systemUiVisibility = (View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY or View.SYSTEM_UI_FLAG_FULLSCREEN
                or View.SYSTEM_UI_FLAG_HIDE_NAVIGATION or View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                or View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION or View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN)
        }
    }

    private fun buildErrorView(): LinearLayout {
        val dp = resources.displayMetrics.density
        fun px(v: Int) = (v * dp).toInt()
        return LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setBackgroundColor(Color.WHITE)
            setPadding(px(28), px(28), px(28), px(28))
            visibility = View.GONE
            addView(TextView(context).apply {
                text = "노트북 서버에 연결할 수 없어요"
                textSize = 22f; setTypeface(typeface, Typeface.BOLD); setTextColor(Color.parseColor("#18234A"))
                gravity = Gravity.CENTER
            })
            errorText = TextView(context).apply {
                textSize = 15f; setTextColor(Color.parseColor("#505B6E")); gravity = Gravity.CENTER
                setPadding(0, px(12), 0, px(18))
            }
            addView(errorText)
            addView(Button(context).apply {
                text = "다시 시도"; setTextColor(Color.WHITE); setBackgroundColor(Color.parseColor("#18234A"))
                setOnClickListener { loadStart() }
            }, LinearLayout.LayoutParams(px(240), px(54)).apply { bottomMargin = px(10) })
            addView(Button(context).apply {
                text = "서버 주소 바꾸기"
                setOnClickListener { openSetup() }
            }, LinearLayout.LayoutParams(px(240), px(54)))
        }
    }

    private fun showError(detail: String) {
        errorText.text = "지금 주소: ${Server.base(this) ?: "(없음)"}\n$detail\n\n" +
            "· 휴대폰과 노트북이 같은 와이파이(핫스팟)에 있나요?\n· 노트북에서 서버가 켜져 있나요?\n" +
            "· 노트북 방화벽(McAfee 등)이 8000·8443 포트를 막고 있지 않나요?"
        errorView.visibility = View.VISIBLE
    }

    private fun openSetup() = startActivity(Intent(this, SetupActivity::class.java))

    private fun addShortcut() {
        val sm = getSystemService(ShortcutManager::class.java) ?: return
        val s = ShortcutInfo.Builder(this, "server")
            .setShortLabel("서버 주소 설정")
            .setLongLabel("노트북 서버 주소 설정")
            .setIcon(Icon.createWithResource(this, R.drawable.ic_shortcut_settings))
            .setIntent(Intent(Intent.ACTION_VIEW).setClass(this, SetupActivity::class.java))
            .build()
        runCatching { sm.dynamicShortcuts = listOf(s) }
    }

    // ── WebView ──────────────────────────────────────────
    @SuppressLint("SetJavaScriptEnabled")
    private fun setupWebView() {
        CookieManager.getInstance().setAcceptCookie(true)
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, false)
        web.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            databaseEnabled = true
            setGeolocationEnabled(true)
            mediaPlaybackRequiresUserGesture = false
            allowFileAccess = false
            allowContentAccess = true
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            loadWithOverviewMode = true
            useWideViewPort = true
            setSupportZoom(false)
            userAgentString = "$userAgentString SISOApp/${BuildConfig.VERSION_NAME} (${BuildConfig.ROLE})"
        }
        web.setDownloadListener { url, _, _, _, _ -> openOutside(Uri.parse(url)) }
        web.webViewClient = Client()
        web.webChromeClient = Chrome()
    }

    private fun loadStart() {
        val base = Server.base(this) ?: return openSetup()
        triedFallback = false
        errorView.visibility = View.GONE
        web.loadUrl(base + BuildConfig.START_PATH)
    }

    private fun openOutside(uri: Uri) {
        try {
            val intent = if (uri.scheme == "intent") Intent.parseUri(uri.toString(), Intent.URI_INTENT_SCHEME)
            else Intent(Intent.ACTION_VIEW, uri)
            intent.addCategory(Intent.CATEGORY_BROWSABLE)
            intent.component = null; intent.selector = null
            startActivity(intent)
        } catch (e: Exception) {
            // intent:// 에 대체 주소가 있으면 그걸 연다
            val fallback = runCatching {
                Intent.parseUri(uri.toString(), Intent.URI_INTENT_SCHEME).getStringExtra("browser_fallback_url")
            }.getOrNull()
            if (fallback != null) runCatching { startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(fallback))) }
            else AlertDialog.Builder(this).setMessage("이 링크를 열 앱이 없어요.\n$uri").setPositiveButton("확인", null).show()
        }
    }

    /** 앱 안에서는 휴대폰 화면 틀(/phone)이나 '홈 화면에 추가' 안내가 필요 없으므로 끈다. */
    private fun quietPwaBits() {
        web.evaluateJavascript(
            "try{localStorage.setItem('siso_a2hs','closed');sessionStorage.setItem('siso_web','1');" +
                "var b=document.getElementById('a2hs');if(b)b.hidden=true;}catch(e){}", null
        )
    }

    private inner class Client : WebViewClient() {
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            val url = request.url
            if (Server.sameServer(this@MainActivity, url.toString())) {
                // 노트북 화면용 휴대폰 틀(/phone?u=...)은 건너뛰고 안쪽 화면을 바로 연다
                if (url.path == "/phone") {
                    val inner = url.getQueryParameter("u")?.takeIf { it.startsWith("/") && !it.startsWith("//") } ?: "/"
                    view.loadUrl(Server.base(this@MainActivity) + inner)
                    return true
                }
                return false
            }
            openOutside(url)
            return true
        }

        override fun onPageStarted(view: WebView, url: String?, favicon: Bitmap?) {
            errorView.visibility = View.GONE
            if (Server.sameServer(this@MainActivity, url)) quietPwaBits()
        }

        override fun onPageFinished(view: WebView, url: String?) {
            if (Server.sameServer(this@MainActivity, url)) quietPwaBits()
            CookieManager.getInstance().flush()
        }

        override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, response: WebResourceResponse) {
            // 서버 버전에 따라 /customer·/counter 가 없으면 예전 주소로 연다
            if (request.isForMainFrame && response.statusCode == 404 && !triedFallback &&
                request.url.path == BuildConfig.START_PATH && BuildConfig.FALLBACK_PATH != BuildConfig.START_PATH
            ) {
                triedFallback = true
                view.post { view.loadUrl(Server.base(this@MainActivity) + BuildConfig.FALLBACK_PATH) }
            }
        }

        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (request.isForMainFrame) showError("(${error.description})")
        }

        override fun onReceivedSslError(view: WebView, handler: SslErrorHandler, error: SslError) {
            val hp = Server.hostPort(error.url ?: "")
            val base = Server.base(this@MainActivity)
            // 설정한 서버가 아니면 항상 거절
            if (hp == null || base == null || !Server.isHttps(base) || hp != Server.hostPort(base)) {
                handler.cancel(); return
            }
            val cert = Server.x509(error.certificate)
            if (cert == null) { handler.cancel(); showError("(인증서를 읽을 수 없어요)"); return }
            if (Server.pinned(this@MainActivity, hp) == Server.fingerprint(cert)) { handler.proceed(); return }
            sslWaiting += handler
            if (sslDialogOpen) return
            sslDialogOpen = true
            Server.askTrust(this@MainActivity, hp, cert) { ok ->
                sslDialogOpen = false
                val waiting = sslWaiting.toList(); sslWaiting.clear()
                if (ok) {
                    waiting.forEach { it.cancel() }
                    loadStart() // 믿기로 한 뒤 처음부터 다시 연다(이제 지문이 맞아서 통과)
                } else {
                    waiting.forEach { it.cancel() }
                    showError("(인증서를 믿지 않아서 연결하지 않았어요)")
                }
            }
        }
    }

    private inner class Chrome : WebChromeClient() {
        override fun onPermissionRequest(request: PermissionRequest) {
            runOnUiThread {
                val fromServer = Server.sameServer(this@MainActivity, request.origin?.toString())
                if (!fromServer || PermissionRequest.RESOURCE_VIDEO_CAPTURE !in request.resources) {
                    request.deny(); return@runOnUiThread
                }
                if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
                    request.grant(arrayOf(PermissionRequest.RESOURCE_VIDEO_CAPTURE))
                } else {
                    pendingWebPermission?.deny()
                    pendingWebPermission = request
                    requestPermissions(arrayOf(Manifest.permission.CAMERA), REQ_CAMERA_WEB)
                }
            }
        }

        override fun onPermissionRequestCanceled(request: PermissionRequest) {
            if (pendingWebPermission == request) pendingWebPermission = null
        }

        override fun onGeolocationPermissionsShowPrompt(origin: String, callback: GeolocationPermissions.Callback) {
            if (!Server.sameServer(this@MainActivity, origin)) { callback.invoke(origin, false, false); return }
            val fine = checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED
            val coarse = checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED
            if (fine || coarse) { callback.invoke(origin, true, false); return }
            pendingGeo = origin to callback
            requestPermissions(arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION), REQ_LOCATION)
        }

        override fun onShowFileChooser(view: WebView, callback: ValueCallback<Array<Uri>>, params: FileChooserParams): Boolean {
            pendingFile?.onReceiveValue(null)
            pendingFile = callback
            pendingFileParams = params
            val wantsImage = params.acceptTypes.none { it.isNotBlank() } || params.acceptTypes.any { it.startsWith("image") || it.isBlank() }
            if (wantsImage && packageManager.hasSystemFeature(PackageManager.FEATURE_CAMERA_ANY) &&
                checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED
            ) {
                requestPermissions(arrayOf(Manifest.permission.CAMERA), REQ_CAMERA_FILE)
            } else launchChooser()
            return true
        }

        override fun onJsAlert(view: WebView, url: String?, message: String?, result: JsResult): Boolean {
            AlertDialog.Builder(this@MainActivity).setMessage(message).setCancelable(false)
                .setPositiveButton("확인") { _, _ -> result.confirm() }.show()
            return true
        }

        override fun onJsConfirm(view: WebView, url: String?, message: String?, result: JsResult): Boolean {
            AlertDialog.Builder(this@MainActivity).setMessage(message).setCancelable(false)
                .setPositiveButton("확인") { _, _ -> result.confirm() }
                .setNegativeButton("취소") { _, _ -> result.cancel() }.show()
            return true
        }

        override fun onJsPrompt(view: WebView, url: String?, message: String?, defaultValue: String?, result: JsPromptResult): Boolean {
            val input = EditText(this@MainActivity).apply { setText(defaultValue ?: "") }
            AlertDialog.Builder(this@MainActivity).setMessage(message).setView(input).setCancelable(false)
                .setPositiveButton("확인") { _, _ -> result.confirm(input.text.toString()) }
                .setNegativeButton("취소") { _, _ -> result.cancel() }.show()
            return true
        }
    }

    // ── 파일 선택(영수증·QR 사진) ─────────────────────────
    private fun launchChooser() {
        val params = pendingFileParams
        val accept = params?.acceptTypes?.filter { it.isNotBlank() }.orEmpty()
        val pick = Intent(Intent.ACTION_GET_CONTENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            type = when {
                accept.isEmpty() -> "*/*"
                accept.size == 1 && accept[0].contains('/') -> accept[0]
                accept.all { it.startsWith("image") || it.startsWith(".") } -> "image/*"
                else -> "*/*"
            }
            val mimes = accept.filter { it.contains('/') }
            if (mimes.size > 1) putExtra(Intent.EXTRA_MIME_TYPES, mimes.toTypedArray())
            if (params?.mode == WebChromeClient.FileChooserParams.MODE_OPEN_MULTIPLE) putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true)
        }
        val extras = mutableListOf<Intent>()
        photoUri = null
        val wantsImage = accept.isEmpty() || accept.any { it.startsWith("image") }
        if (wantsImage && checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
            runCatching {
                val dir = File(cacheDir, "photos").apply { mkdirs() }
                val file = File(dir, "siso_${System.currentTimeMillis()}.jpg")
                val uri = FileProvider.getUriForFile(this, "$packageName.files", file)
                photoUri = uri
                extras += Intent(MediaStore.ACTION_IMAGE_CAPTURE).putExtra(MediaStore.EXTRA_OUTPUT, uri)
                    .addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION or Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
        }
        val chooser = Intent.createChooser(pick, "사진 고르기").apply {
            if (extras.isNotEmpty()) putExtra(Intent.EXTRA_INITIAL_INTENTS, extras.toTypedArray())
        }
        try {
            startActivityForResult(chooser, REQ_FILE)
        } catch (e: ActivityNotFoundException) {
            pendingFile?.onReceiveValue(null); pendingFile = null
        }
    }

    @Deprecated("Activity API")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != REQ_FILE) return
        val cb = pendingFile ?: return
        pendingFile = null
        var result: Array<Uri>? = null
        if (resultCode == RESULT_OK) {
            val clip = data?.clipData
            result = when {
                clip != null && clip.itemCount > 0 -> Array(clip.itemCount) { clip.getItemAt(it).uri }
                data?.data != null -> arrayOf(data.data!!)
                photoUri != null && File(cacheDir, "photos").listFiles()?.any { it.length() > 0 } == true -> arrayOf(photoUri!!)
                else -> null
            }
        }
        cb.onReceiveValue(result)
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        val granted = grantResults.any { it == PackageManager.PERMISSION_GRANTED }
        when (requestCode) {
            REQ_CAMERA_WEB -> {
                val r = pendingWebPermission; pendingWebPermission = null
                if (r != null) { if (granted) r.grant(arrayOf(PermissionRequest.RESOURCE_VIDEO_CAPTURE)) else r.deny() }
            }
            REQ_LOCATION -> {
                val g = pendingGeo; pendingGeo = null
                g?.second?.invoke(g.first, granted, false)
            }
            REQ_CAMERA_FILE -> launchChooser()
        }
    }

    // ── 뒤로 가기 ────────────────────────────────────────
    @Deprecated("Activity API")
    override fun onBackPressed() {
        if (errorView.visibility != View.VISIBLE && web.canGoBack()) { web.goBack(); return }
        AlertDialog.Builder(this)
            .setTitle(getString(R.string.app_name) + " · " + Server.versionLabel())
            .setItems(arrayOf("새로고침", "서버 주소 바꾸기", "앱 나가기", "닫기")) { _, which ->
                when (which) {
                    0 -> { web.clearCache(true); if (web.url != null) web.reload() else loadStart() }
                    1 -> openSetup()
                    2 -> finish()
                }
            }.show()
    }

    override fun onDestroy() {
        pendingFile?.onReceiveValue(null)
        pendingWebPermission?.deny()
        sslWaiting.forEach { it.cancel() }
        web.destroy()
        super.onDestroy()
    }
}
