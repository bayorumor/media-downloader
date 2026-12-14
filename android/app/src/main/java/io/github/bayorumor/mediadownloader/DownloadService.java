package io.github.bayorumor.mediadownloader;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.IBinder;
import android.os.PowerManager;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;

import java.util.List;

/**
 * Keeps the app (and with it the Python downloads) running while files
 * download, with the progress in a notification.
 */
public class DownloadService extends Service {
    private static final String CHANNEL = "downloads";
    private static final int PROGRESS = 1;
    private static final int FINISHED = 2;

    private HandlerThread thread;
    private Handler handler;
    private PowerManager.WakeLock wakeLock;
    private String last = "";

    @Override
    public void onCreate() {
        super.onCreate();
        getSystemService(NotificationManager.class).createNotificationChannel(
                new NotificationChannel(CHANNEL, "Downloads", NotificationManager.IMPORTANCE_LOW));
        thread = new HandlerThread("download-status");
        thread.start();
        handler = new Handler(thread.getLooper());
        wakeLock = getSystemService(PowerManager.class)
                .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "MediaDownloader:download");
        wakeLock.acquire(6 * 60 * 60 * 1000L);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        startForeground(PROGRESS, notification("Downloading…", 0, 0, true),
                ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC);
        handler.removeCallbacksAndMessages(null);
        handler.postDelayed(this::poll, 1000);
        return START_NOT_STICKY;
    }

    private void poll() {
        PyObject status = Python.getInstance().getModule("android_main")
                .callAttr("download_status");
        NotificationManager notifications = getSystemService(NotificationManager.class);
        if (status == null) {
            if (!last.isEmpty()) {
                notifications.notify(FINISHED, notification("Downloads finished", 0, 0, false));
            }
            stopForeground(STOP_FOREGROUND_REMOVE);
            stopSelf();
            return;
        }
        List<PyObject> values = status.asList();
        last = values.get(0).toString();
        notifications.notify(PROGRESS,
                notification(last, values.get(1).toInt(), values.get(2).toInt(), true));
        handler.postDelayed(this::poll, 2000);
    }

    private Notification notification(String text, int done, int total, boolean ongoing) {
        PendingIntent open = PendingIntent.getActivity(this, 0,
                new Intent(this, MainActivity.class), PendingIntent.FLAG_IMMUTABLE);
        Notification.Builder builder = new Notification.Builder(this, CHANNEL)
                .setSmallIcon(R.drawable.ic_notification)
                .setContentTitle("Media Downloader")
                .setContentText(text)
                .setContentIntent(open)
                .setOnlyAlertOnce(true)
                .setAutoCancel(!ongoing)
                .setOngoing(ongoing);
        if (ongoing) builder.setProgress(total, done, total == 0);
        return builder.build();
    }

    @Override
    public void onDestroy() {
        thread.quitSafely();
        if (wakeLock.isHeld()) wakeLock.release();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
