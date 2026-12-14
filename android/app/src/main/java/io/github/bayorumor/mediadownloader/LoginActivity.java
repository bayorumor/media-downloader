package io.github.bayorumor.mediadownloader;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.graphics.Insets;
import android.os.Bundle;
import android.view.Gravity;
import android.view.WindowInsets;
import android.webkit.CookieManager;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;

import java.util.List;

/**
 * A platform's own login page. The phone's browsers don't share their cookies
 * with apps, so the login happens here and its cookies are saved for the
 * downloads.
 */
public class LoginActivity extends Activity {
    static final String PLATFORM = "platform";

    private WebView web;
    private String platform;
    private String[] domains;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        platform = getIntent().getStringExtra(PLATFORM);
        List<PyObject> info = Python.getInstance().getModule("android_main")
                .callAttr("login_info", platform).asList();
        String name = info.get(0).toString();
        String url = info.get(1).toString();
        domains = new String[info.size() - 2];
        for (int i = 0; i < domains.length; i++) domains[i] = info.get(i + 2).toString();

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            Insets bars = insets.getInsets(
                    WindowInsets.Type.systemBars() | WindowInsets.Type.ime());
            view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
            return WindowInsets.CONSUMED;
        });

        LinearLayout bar = new LinearLayout(this);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        Button cancel = new Button(this);
        cancel.setText("Cancel");
        cancel.setOnClickListener(v -> finish());
        TextView title = new TextView(this);
        title.setText(name);
        title.setGravity(Gravity.CENTER);
        title.setTextSize(16);
        Button save = new Button(this);
        save.setText("Save login");
        save.setOnClickListener(v -> save(save));
        bar.addView(cancel);
        bar.addView(title, new LinearLayout.LayoutParams(0, -2, 1));
        bar.addView(save);

        TextView hint = new TextView(this);
        hint.setText("Sign in, then tap Save login.");
        hint.setPadding(32, 0, 32, 16);
        hint.setGravity(Gravity.CENTER);

        web = new WebView(this);
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, true);
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                // Links that would open the platform's own app go nowhere.
                String scheme = request.getUrl().getScheme();
                return !"https".equals(scheme) && !"http".equals(scheme);
            }
        });

        root.addView(bar);
        root.addView(hint);
        root.addView(web, new LinearLayout.LayoutParams(-1, 0, 1));
        setContentView(root);
        MainActivity.styleSystemBars(this);
        web.loadUrl(url);
    }

    private void save(Button button) {
        button.setEnabled(false);
        button.setText("Saving…");
        CookieManager cookies = CookieManager.getInstance();
        cookies.flush();
        String[] headers = new String[domains.length];
        for (int i = 0; i < domains.length; i++) {
            String header = cookies.getCookie("https://www." + domains[i]);
            headers[i] = header != null ? header : "";
        }
        new Thread(() -> {
            String error = Python.getInstance().getModule("android_main")
                    .callAttr("save_login", platform, domains, headers).toString();
            runOnUiThread(() -> {
                if (error.isEmpty()) {
                    setResult(RESULT_OK, new Intent().putExtra(PLATFORM, platform));
                    finish();
                } else {
                    button.setEnabled(true);
                    button.setText("Save login");
                    new AlertDialog.Builder(this).setMessage(error)
                            .setPositiveButton("OK", null).show();
                }
            });
        }).start();
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (web.canGoBack()) web.goBack();
        else super.onBackPressed();
    }
}
