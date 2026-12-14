package io.github.bayorumor.mediadownloader;

import android.Manifest;
import android.app.Activity;
import android.app.DownloadManager;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.graphics.Insets;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.util.Log;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.Toast;
import android.view.WindowInsets;
import android.view.WindowInsetsController;

import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;

/** The app's window: a WebView on the local Python server. */
public class MainActivity extends Activity {
    private static final String TAG = "MediaDownloader";
    private static final int LOGIN = 1;

    private WebView web;
    private boolean pageReady;
    private String sharedText;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        FrameLayout root = new FrameLayout(this);
        web = new WebView(this);
        root.addView(web);
        // Keep the page clear of the status bar, gesture bar and keyboard.
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            Insets bars = insets.getInsets(
                    WindowInsets.Type.systemBars() | WindowInsets.Type.ime());
            view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
            return WindowInsets.CONSUMED;
        });
        setContentView(root);
        styleSystemBars(this);

        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        web.setBackgroundColor(getColor(R.color.background));
        web.addJavascriptInterface(new Bridge(), "Native");
        web.setWebChromeClient(new WebChromeClient());    // alert() dialogs
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri url = request.getUrl();
                if ("127.0.0.1".equals(url.getHost())) return false;
                open(url);      // post links and release pages go to the browser
                return true;
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                if (url.startsWith("http://127.0.0.1")) {
                    pageReady = true;
                    deliverShare();
                }
            }
        });

        web.loadData("<body style='background:transparent;color:gray;"
                + "font:16px sans-serif;padding:32px'>Starting…</body>", "text/html", "utf-8");
        readShare(getIntent());
        new Thread(this::startServer).start();
    }

    private void startServer() {
        try {
            File statics = new File(getFilesDir(), "static");
            copyAssets("static", statics);
            if (!Python.isStarted()) {
                Python.start(new AndroidPlatform(getApplicationContext()));
            }
            File downloads = new File(Environment.getExternalStoragePublicDirectory(
                    Environment.DIRECTORY_DOWNLOADS), "MediaDownloader");
            String url = Python.getInstance().getModule("android_main")
                    .callAttr("start", getFilesDir().getAbsolutePath(),
                            statics.getAbsolutePath(), downloads.getAbsolutePath())
                    .toString();
            runOnUiThread(() -> web.loadUrl(url));
        } catch (Exception e) {
            Log.e(TAG, "couldn't start", e);
            String message = String.valueOf(e.getMessage());
            runOnUiThread(() -> web.loadData("<pre style='white-space:pre-wrap;color:gray;"
                    + "padding:24px'>Couldn't start:\n" + android.text.TextUtils.htmlEncode(message)
                    + "</pre>", "text/html", "utf-8"));
        }
    }

    private void copyAssets(String folder, File target) throws IOException {
        if (!target.isDirectory() && !target.mkdirs()) {
            throw new IOException("can't create " + target);
        }
        for (String name : getAssets().list(folder)) {
            try (InputStream in = getAssets().open(folder + "/" + name);
                 OutputStream out = new FileOutputStream(new File(target, name))) {
                byte[] buffer = new byte[65536];
                for (int n; (n = in.read(buffer)) > 0; ) out.write(buffer, 0, n);
            }
        }
    }

    /** Dark status bar icons on the light theme, light ones on the dark. */
    static void styleSystemBars(Activity activity) {
        boolean night = (activity.getResources().getConfiguration().uiMode
                & Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES;
        int light = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
        activity.getWindow().getDecorView().getWindowInsetsController()
                .setSystemBarsAppearance(night ? 0 : light, light);
    }

    private void open(Uri url) {
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, url));
        } catch (ActivityNotFoundException e) {
            Toast.makeText(this, "No app can open this link", Toast.LENGTH_SHORT).show();
        }
    }

    // ---- links shared from other apps

    private void readShare(Intent intent) {
        if (intent != null && Intent.ACTION_SEND.equals(intent.getAction())) {
            sharedText = intent.getStringExtra(Intent.EXTRA_TEXT);
            intent.setAction(null);     // don't scan it again on rotation
        }
    }

    private void deliverShare() {
        if (sharedText == null) return;
        script("window.appShare && window.appShare(" + JSONObject.quote(sharedText) + ")");
        sharedText = null;
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        readShare(intent);
        if (pageReady) deliverShare();
    }

    // ---- navigation

    private void script(String code) {
        web.evaluateJavascript(code, null);
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        // The page closes a dialog or goes up a folder if it can.
        web.evaluateJavascript("!!(window.appBack && window.appBack())", handled -> {
            if (!"true".equals(handled)) moveTaskToBack(true);
        });
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        if (request == LOGIN && data != null) {
            script("window.onLoginDone && window.onLoginDone("
                    + JSONObject.quote(data.getStringExtra(LoginActivity.PLATFORM)) + ")");
        }
    }

    /** What the page can ask the app to do. */
    private class Bridge {
        @JavascriptInterface
        public void login(String platform) {
            runOnUiThread(() -> startActivityForResult(
                    new Intent(MainActivity.this, LoginActivity.class)
                            .putExtra(LoginActivity.PLATFORM, platform), LOGIN));
        }

        @JavascriptInterface
        public void logout() {
            // Forget the login page's session too, so the next login starts fresh.
            runOnUiThread(() -> CookieManager.getInstance().removeAllCookies(null));
        }

        @JavascriptInterface
        public void openUrl(String url) {
            runOnUiThread(() -> open(Uri.parse(url)));
        }

        @JavascriptInterface
        public void openDownloads() {
            runOnUiThread(() -> {
                try {
                    startActivity(new Intent(DownloadManager.ACTION_VIEW_DOWNLOADS));
                } catch (ActivityNotFoundException e) {
                    Toast.makeText(MainActivity.this,
                            "Look in Download/MediaDownloader", Toast.LENGTH_LONG).show();
                }
            });
        }

        @JavascriptInterface
        public void downloadStarted() {
            runOnUiThread(() -> {
                if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(
                        Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                    requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 0);
                }
                startForegroundService(new Intent(MainActivity.this, DownloadService.class));
            });
        }

        /** Restart the process, which loads newly installed updates. */
        @JavascriptInterface
        public void restart() {
            runOnUiThread(() -> {
                Intent launch = getPackageManager().getLaunchIntentForPackage(getPackageName());
                startActivity(Intent.makeRestartActivityTask(launch.getComponent()));
                Runtime.getRuntime().exit(0);
            });
        }
    }
}
