import os
import logging
import subprocess
from flask import Flask, request, render_template, redirect, url_for, flash
from werkzeug.utils import secure_filename
import moviepy.editor as mp
from moviepy.video.fx.all import crop
import whisper

UPLOAD_FOLDER = 'uploads'
CLIPS_FOLDER = 'static/clips'
ALLOWED_EXTENSIONS = {'mp4', 'mov', 'avi'}

app = Flask(__name__)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.config['CLIPS_FOLDER'] = CLIPS_FOLDER
app.secret_key = 'super secret key'

logging.basicConfig(level=logging.INFO)

def allowed_file(filename):
    return '.' in filename and \
           filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def to_srt_time(seconds):
    """Converts seconds to SRT time format."""
    hrs, rem = divmod(seconds, 3600)
    mins, rem = divmod(rem, 60)
    secs, ms = divmod(rem, 1)
    return f"{int(hrs):02}:{int(mins):02}:{int(secs):02},{int(ms*1000):03}"

def generate_srt(words):
    """Generates SRT content from a list of words with timestamps."""
    srt_content = []
    for i, word in enumerate(words):
        start_time = to_srt_time(word['start'])
        end_time = to_srt_time(word['end'])
        srt_content.append(f"{i+1}\n{start_time} --> {end_time}\n{word['word']}\n")
    return "\n".join(srt_content)

def process_video(video_path):
    try:
        app.logger.info(f"Processing video: {video_path}")
        video = mp.VideoFileClip(video_path)
        audio_path = video_path + ".mp3"
        video.audio.write_audiofile(audio_path)

        model = whisper.load_model("base")
        result = model.transcribe(audio_path, word_timestamps=True)

        os.remove(audio_path)
        return result
    except Exception as e:
        app.logger.error(f"Error processing video: {e}", exc_info=True)
        return None

def create_shorts(video_path, transcription):
    try:
        app.logger.info("Starting to create shorts with subtitles using ffmpeg.")
        original_video = mp.VideoFileClip(video_path)
        clip_paths = []

        for i, segment in enumerate(transcription['segments']):
            start_time = segment['start']
            end_time = segment['end']

            app.logger.info(f"Creating clip for segment {i}: {start_time:.2f}s to {end_time:.2f}s")

            temp_clip_path = f"temp_clip_{i}.mp4"
            subclip = original_video.subclip(start_time, end_time)

            (w, h) = subclip.size
            target_ratio = 9.0 / 16.0
            if w / h > target_ratio:
                new_w = int(h * target_ratio)
                subclip = crop(subclip, width=new_w, height=h, x_center=w/2, y_center=h/2)
            else:
                new_h = int(w / target_ratio)
                subclip = crop(subclip, width=w, height=new_h, x_center=w/2, y_center=h/2)
            subclip = subclip.resize(height=1080)

            subclip.write_videofile(temp_clip_path, codec="libx264", audio_codec="aac")

            segment_words = segment['words']
            # Adjust word timestamps to be relative to the subclip
            for word in segment_words:
                word['start'] -= start_time
                word['end'] -= start_time

            srt_content = generate_srt(segment_words)
            srt_path = f"temp_subs_{i}.srt"
            with open(srt_path, "w") as f:
                f.write(srt_content)

            clip_filename = f"clip_{i}.mp4"
            clip_filepath = os.path.join(app.config['CLIPS_FOLDER'], clip_filename)

            ffmpeg_command = [
                'ffmpeg', '-i', temp_clip_path, '-vf',
                f"subtitles={srt_path}:force_style='Fontsize=16,PrimaryColour=&HFFFFFF,BorderStyle=3'",
                '-y', clip_filepath
            ]
            subprocess.run(ffmpeg_command, check=True)

            clip_paths.append(clip_filepath)

            os.remove(temp_clip_path)
            os.remove(srt_path)

        return clip_paths
    except Exception as e:
        app.logger.error(f"Error creating shorts: {e}", exc_info=True)
        return []

@app.route('/', methods=['GET', 'POST'])
def upload_file():
    if request.method == 'POST':
        if 'video' not in request.files:
            flash('No file part')
            return redirect(request.url)
        file = request.files['video']
        if file.filename == '':
            flash('No selected file')
            return redirect(request.url)
        if file and allowed_file(file.filename):
            filename = secure_filename(file.filename)
            filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
            file.save(filepath)
            flash('File successfully uploaded. Processing...')
            return redirect(url_for('processing_page', filename=filename))

    return render_template('index.html')

@app.route('/processing/<filename>')
def processing_page(filename):
    filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
    transcription = process_video(filepath)

    if transcription:
        clip_paths = create_shorts(filepath, transcription)
        if clip_paths:
            relative_clip_paths = [os.path.join('clips', os.path.basename(p)) for p in clip_paths]
            return render_template('results.html', clips=relative_clip_paths)
        else:
            return "Error creating shorts. Check logs for details."
    else:
        return "Error processing video. Check logs for details."

if __name__ == '__main__':
    if not os.path.exists(CLIPS_FOLDER):
        os.makedirs(CLIPS_FOLDER)
    app.run(host='0.0.0.0', port=8080, debug=True)
