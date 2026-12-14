package io.github.bayorumor.mediadownloader;

import android.media.MediaCodec;
import android.media.MediaExtractor;
import android.media.MediaFormat;
import android.media.MediaMuxer;

import java.io.IOException;
import java.nio.ByteBuffer;

/**
 * Joins a video-only and an audio-only file into one MP4 without
 * re-encoding, with Android's own muxer (the desktop app uses ffmpeg).
 * Called from downloader.py.
 */
public final class Muxer {
    private Muxer() {
    }

    public static void merge(String videoPath, String audioPath, String outputPath)
            throws IOException {
        MediaExtractor video = new MediaExtractor();
        MediaExtractor audio = new MediaExtractor();
        MediaMuxer muxer = null;
        try {
            MediaFormat videoFormat = select(video, videoPath, "video/");
            MediaFormat audioFormat = select(audio, audioPath, "audio/");
            muxer = new MediaMuxer(outputPath, MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4);
            if (videoFormat.containsKey("rotation-degrees")) {
                muxer.setOrientationHint(videoFormat.getInteger("rotation-degrees"));
            }
            int videoTrack = muxer.addTrack(videoFormat);
            int audioTrack = muxer.addTrack(audioFormat);
            muxer.start();

            int size = Math.max(maxSize(videoFormat), maxSize(audioFormat));
            ByteBuffer buffer = ByteBuffer.allocateDirect(size);
            // AAC starts a little before zero; the muxer wants no negative times.
            long start = Math.min(0, Math.min(video.getSampleTime(), audio.getSampleTime()));
            // Interleave by time, so players don't have to seek back and forth.
            while (true) {
                // A negative time is a real sample; only the track index says "done".
                boolean moreVideo = video.getSampleTrackIndex() >= 0;
                boolean moreAudio = audio.getSampleTrackIndex() >= 0;
                if (!moreVideo && !moreAudio) break;
                boolean takeVideo = moreVideo
                        && (!moreAudio || video.getSampleTime() <= audio.getSampleTime());
                copy(takeVideo ? video : audio, muxer,
                        takeVideo ? videoTrack : audioTrack, buffer, start);
            }
            muxer.stop();
        } finally {
            if (muxer != null) muxer.release();
            video.release();
            audio.release();
        }
    }

    private static MediaFormat select(MediaExtractor extractor, String path, String kind)
            throws IOException {
        extractor.setDataSource(path);
        for (int i = 0; i < extractor.getTrackCount(); i++) {
            MediaFormat format = extractor.getTrackFormat(i);
            if (format.getString(MediaFormat.KEY_MIME).startsWith(kind)) {
                extractor.selectTrack(i);
                return format;
            }
        }
        throw new IOException("no " + kind + " track in " + path);
    }

    private static int maxSize(MediaFormat format) {
        int declared = format.containsKey(MediaFormat.KEY_MAX_INPUT_SIZE)
                ? format.getInteger(MediaFormat.KEY_MAX_INPUT_SIZE) : 0;
        return Math.max(declared, 8 * 1024 * 1024);
    }

    private static void copy(MediaExtractor from, MediaMuxer to, int track, ByteBuffer buffer,
            long start) {
        MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
        int size = from.readSampleData(buffer, 0);
        if (size >= 0) {
            boolean key = (from.getSampleFlags() & MediaExtractor.SAMPLE_FLAG_SYNC) != 0;
            info.set(0, size, from.getSampleTime() - start, key ? MediaCodec.BUFFER_FLAG_KEY_FRAME : 0);
            to.writeSampleData(track, buffer, info);
        }
        from.advance();
    }
}
