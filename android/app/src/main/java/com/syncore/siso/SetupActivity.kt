package com.syncore.siso

import android.app.Activity
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.WindowInsets
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import java.net.HttpURLConnection
import java.net.URL
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLHandshakeException
import javax.net.ssl.X509TrustManager

/** 노트북 서버 주소를 넣고 연결을 시험하는 화면. 처음 실행할 때, 그리고 메뉴·앱 바로가기에서 연다. */
class SetupActivity : Activity() {
    private lateinit var input: EditText
    private lateinit var status: TextView
    private lateinit var note: TextView
    private val main = Handler(Looper.getMainLooper())

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val dp = resources.displayMetrics.density
        fun px(v: Int) = (v * dp).toInt()

        val col = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(24), px(28), px(24), px(24))
        }
        col.addView(TextView(this).apply {
            text = "${getString(R.string.app_name)} · 서버 주소"
            textSize = 24f; setTypeface(typeface, Typeface.BOLD); setTextColor(Color.parseColor("#18234A"))
        })
        col.addView(TextView(this).apply {
            text = "기본은 공개 서버예요. 웹 공개 링크와 같은 데이터를 써요.\n" +
                "노트북 서버를 쓰려면 노트북 IP와 포트를 넣어 주세요. 예: 10.237.59.21:8443"
            textSize = 15f; setTextColor(Color.parseColor("#505B6E")); setPadding(0, px(10), 0, px(14))
        })
        input = EditText(this).apply {
            hint = "10.237.59.21:8443"
            textSize = 20f
            isSingleLine = true
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            imeOptions = EditorInfo.IME_ACTION_GO
            setText(Server.base(this@SetupActivity).removePrefix("https://"))
            setOnEditorActionListener { _, id, _ -> if (id == EditorInfo.IME_ACTION_GO) { test(saveAfter = true); true } else false }
        }
        col.addView(Button(this).apply {
            text = "공개 서버로 연결 (기본)"; setTextColor(Color.parseColor("#18234A")); setBackgroundColor(Color.parseColor("#FFA733"))
            setOnClickListener { input.setText(Server.PUBLIC_BASE.removePrefix("https://")); test(saveAfter = true) }
        }, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, px(56)).apply { bottomMargin = px(14) })
        col.addView(TextView(this).apply { text = "노트북 서버 주소"; textSize = 14f; setTextColor(Color.parseColor("#505B6E")) })
        col.addView(input)
        note = TextView(this).apply {
            textSize = 13f; setTextColor(Color.parseColor("#8A4B08")); setPadding(0, px(6), 0, 0)
            text = "http:// 로 넣어도 되지만, 카메라(QR·바코드 스캔)와 위치는 https에서만 돼요."
        }
        col.addView(note)

        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; setPadding(0, px(18), 0, 0) }
        row.addView(Button(this).apply { text = "연결 테스트"; setOnClickListener { test(saveAfter = false) } },
            LinearLayout.LayoutParams(0, px(56), 1f).apply { marginEnd = px(8) })
        row.addView(Button(this).apply {
            text = "저장하고 시작"; setTextColor(Color.WHITE); setBackgroundColor(Color.parseColor("#18234A"))
            setOnClickListener { test(saveAfter = true) }
        }, LinearLayout.LayoutParams(0, px(56), 1f))
        col.addView(row)

        status = TextView(this).apply { textSize = 15f; setPadding(0, px(16), 0, 0) }
        col.addView(status)
        col.addView(TextView(this).apply {
            textSize = 13f; setTextColor(Color.parseColor("#505B6E")); setPadding(0, px(22), 0, 0)
            text = "공개 서버가 잠들어 있으면 처음 연결에 30초~1분 걸려요.\n\n노트북 서버가 연결이 안 되면\n· 휴대폰과 노트북이 같은 와이파이(핫스팟)에 있는지\n· 노트북에서 서버(8000·8443)가 켜져 있는지\n" +
                "· 노트북 방화벽(McAfee 등)이 python 또는 8000·8443 포트를 허용하는지\n확인해 주세요.\n\n" +
                Server.versionLabel()
        })

        val scroll = ScrollView(this).apply { addView(col); isFillViewport = true }
        setContentView(scroll)
        if (Build.VERSION.SDK_INT >= 30) {
            scroll.setOnApplyWindowInsetsListener { v, insets ->
                val b = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.ime())
                v.setPadding(b.left, b.top, b.right, b.bottom); insets
            }
        }
    }

    private fun setStatus(text: String, ok: Boolean?) {
        status.text = text
        status.setTextColor(Color.parseColor(when (ok) { true -> "#137A3E"; false -> "#B42318"; null -> "#505B6E" }))
    }

    /** 서버 "/" 를 열어 본다. https면 저장된 지문과 비교하고, 처음이면 지문을 보여 주고 믿을지 묻는다. */
    private fun test(saveAfter: Boolean) {
        val base = Server.normalize(input.text.toString())
        if (base == null) { setStatus("주소 형식을 확인해 주세요. 예: 10.237.59.21:8443", false); return }
        note.visibility = if (Server.isHttps(base)) View.GONE else View.VISIBLE
        val hp = Server.hostPort(base)!!
        setStatus("연결 확인 중… $base", null)
        Thread {
            var seen: X509Certificate? = null
            val result: Result<Int> = runCatching {
                val conn = URL("$base/").openConnection() as HttpURLConnection
                conn.connectTimeout = 5000; conn.readTimeout = 8000; conn.instanceFollowRedirects = false
                if (conn is HttpsURLConnection && Server.isLanHost(Uri.parse(base).host)) {
                    val pinnedFp = Server.pinned(this, hp)
                    val tm = object : X509TrustManager {
                        override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) =
                            throw CertificateException("client")
                        override fun checkServerTrusted(chain: Array<out X509Certificate>, authType: String?) {
                            seen = chain[0]
                            if (pinnedFp == null || Server.fingerprint(chain[0]) != pinnedFp) throw CertificateException("not pinned")
                        }
                        override fun getAcceptedIssuers(): Array<X509Certificate> = arrayOf()
                    }
                    val ctx = SSLContext.getInstance("TLS"); ctx.init(null, arrayOf(tm), null)
                    conn.sslSocketFactory = ctx.socketFactory
                    // 신원은 위의 지문 비교로 확인하므로, 접속한 주소가 설정한 주소와 같은지만 본다.
                    conn.hostnameVerifier = javax.net.ssl.HostnameVerifier { h, _ -> hp.startsWith(h.lowercase() + ":") }
                }
                conn.requestMethod = "GET"
                val code = conn.responseCode
                conn.disconnect(); code
            }
            main.post {
                if (isFinishing) return@post
                val err = result.exceptionOrNull()
                val cert = seen
                if (err != null && cert != null && (err is SSLHandshakeException || err.cause is CertificateException || err is CertificateException)) {
                    Server.askTrust(this, hp, cert) { ok ->
                        if (ok) test(saveAfter) else setStatus("인증서를 믿지 않아서 연결하지 않았어요.", false)
                    }
                    return@post
                }
                if (err != null) {
                    setStatus("서버에 연결할 수 없어요.\n$base\n(${err.javaClass.simpleName}: ${err.message ?: ""})", false)
                    return@post
                }
                val code = result.getOrNull() ?: 0
                if (code in 200..399) {
                    setStatus("연결됐어요 ✓ (응답 $code)", true)
                    if (saveAfter) {
                        Server.saveBase(this, base)
                        startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP)
                            .putExtra(MainActivity.EXTRA_RELOAD, true))
                        finish()
                    }
                } else setStatus("서버가 응답했지만 상태가 이상해요 (응답 $code).", false)
            }
        }.start()
    }
}
