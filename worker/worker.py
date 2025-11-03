import redis
import jsonpickle
import os
import sys
import io
import tempfile
import shutil
import requests
from minio import Minio
from minio.error import S3Error

##
## Configure Redis and MinIO connection
##
redisHost = os.getenv("REDIS_HOST") or "localhost"
redisPort = os.getenv("REDIS_PORT") or 6379

minioHost = os.getenv("MINIO_HOST") or "localhost:9000"
minioUser = os.getenv("MINIO_USER") or "rootuser"
minioPasswd = os.getenv("MINIO_PASSWD") or "rootpass123"

# Redis client
redisClient = redis.StrictRedis(host=redisHost, port=redisPort, db=0, decode_responses=False)

# MinIO client
minioClient = Minio(
    minioHost,
    access_key=minioUser,
    secret_key=minioPasswd,
    secure=False
)

##
## Logging support
##
def log_info(message):
    print(f"INFO: {message}", file=sys.stdout)
    sys.stdout.flush()
    try:
        redisClient.lpush('logging', f"worker INFO: {message}")
    except Exception as e:
        print(f"Failed to log to Redis: {e}", file=sys.stderr)

def log_debug(message):
    print(f"DEBUG: {message}", file=sys.stdout)
    sys.stdout.flush()
    try:
        redisClient.lpush('logging', f"worker DEBUG: {message}")
    except Exception as e:
        print(f"Failed to log to Redis: {e}", file=sys.stderr)

##
## Process song with DEMUCS
##
def process_song(song_hash, callback_info):
    """
    Download song from MinIO, run DEMUCS separation, upload results
    """
    temp_dir = None
    
    try:
        log_info(f"Processing song: {song_hash}")
        
        # Create temporary directory for processing
        temp_dir = tempfile.mkdtemp(prefix=f"demucs_{song_hash}_")
        input_file = os.path.join(temp_dir, f"{song_hash}.mp3")
        output_dir = os.path.join(temp_dir, "output")
        
        log_debug(f"Temp directory: {temp_dir}")
        
        # Download MP3 from MinIO queue bucket
        log_info(f"Downloading {song_hash}.mp3 from MinIO")
        minioClient.fget_object("queue", f"{song_hash}.mp3", input_file)
        
        file_size = os.path.getsize(input_file)
        log_info(f"Downloaded {song_hash}.mp3 ({file_size} bytes)")
        
        # Run DEMUCS separation
        log_info(f"Starting DEMUCS separation for {song_hash}")
        
        # DEMUCS command: outputs to mdx_extra_q subdirectory by default
        demucs_cmd = f"python3 -m demucs.separate --mp3 --out {output_dir} {input_file}"
        
        log_debug(f"Running command: {demucs_cmd}")
        
        result = os.system(demucs_cmd)
        
        if result != 0:
            log_info(f"DEMUCS failed with exit code: {result}")
            return False
        
        log_info(f"DEMUCS separation completed for {song_hash}")
        
        # Find the separated tracks
        # DEMUCS outputs to: output_dir/mdx_extra_q/song_hash/
        separated_dir = os.path.join(output_dir, "mdx_extra_q", song_hash)
        
        if not os.path.exists(separated_dir):
            log_info(f"Output directory not found: {separated_dir}")
            # Try alternative structure (htdemucs model)
            separated_dir = os.path.join(output_dir, "htdemucs", song_hash)
            if not os.path.exists(separated_dir):
                log_info(f"Alternative output directory also not found: {separated_dir}")
                return False
        
        log_debug(f"Separated tracks directory: {separated_dir}")
        
        # Upload separated tracks to MinIO output bucket
        tracks = ['vocals.mp3', 'drums.mp3', 'bass.mp3', 'other.mp3']
        uploaded_tracks = []
        
        for track in tracks:
            track_path = os.path.join(separated_dir, track)
            
            if os.path.exists(track_path):
                object_name = f"{song_hash}-{track}"
                log_info(f"Uploading {object_name} to MinIO output bucket")
                
                minioClient.fput_object(
                    "output",
                    object_name,
                    track_path,
                    content_type="audio/mpeg"
                )
                
                track_size = os.path.getsize(track_path)
                log_info(f"Uploaded {object_name} ({track_size} bytes)")
                uploaded_tracks.append(track)
            else:
                log_info(f"Track not found: {track_path}")
        
        log_info(f"Successfully uploaded {len(uploaded_tracks)} tracks for {song_hash}")
        
        # Call webhook callback if provided
        if callback_info:
            try:
                callback_url = callback_info.get('url')
                callback_data = callback_info.get('data', {})
                
                if callback_url:
                    log_info(f"Calling webhook: {callback_url}")
                    
                    callback_data['status'] = 'complete'
                    callback_data['hash'] = song_hash
                    callback_data['tracks'] = uploaded_tracks
                    
                    response = requests.post(
                        callback_url,
                        json=callback_data,
                        timeout=10
                    )
                    
                    log_info(f"Webhook response: {response.status_code}")
            except Exception as e:
                log_info(f"Webhook failed (non-critical): {str(e)}")
        
        return True
        
    except S3Error as e:
        log_info(f"MinIO error processing {song_hash}: {str(e)}")
        return False
    except Exception as e:
        log_info(f"Error processing {song_hash}: {str(e)}")
        import traceback
        traceback.print_exc()
        return False
    finally:
        # Cleanup temporary directory
        if temp_dir and os.path.exists(temp_dir):
            try:
                shutil.rmtree(temp_dir)
                log_debug(f"Cleaned up temp directory: {temp_dir}")
            except Exception as e:
                log_debug(f"Failed to cleanup temp directory: {str(e)}")

##
## Main worker loop
##
def main():
    log_info("Worker starting...")
    log_info(f"Redis: {redisHost}:{redisPort}")
    log_info(f"MinIO: {minioHost}")
    log_info("Waiting for work...")
    
    while True:
        try:
            # Blocking pop - waits for work
            work = redisClient.blpop("toWorker", timeout=0)
            
            if work is None:
                continue
            
            # work is a tuple: (key, value)
            work_data = work[1]
            
            # Decode work message
            work_message = jsonpickle.decode(work_data)
            
            song_hash = work_message.get('hash')
            callback_info = work_message.get('callback')
            
            if not song_hash:
                log_info("Received invalid work message (no hash)")
                continue
            
            log_info(f"Received work for song: {song_hash}")
            
            # Process the song
            success = process_song(song_hash, callback_info)
            
            if success:
                log_info(f"Successfully processed {song_hash}")
            else:
                log_info(f"Failed to process {song_hash}")
            
        except KeyboardInterrupt:
            log_info("Worker shutting down (KeyboardInterrupt)")
            break
        except Exception as e:
            log_info(f"Error in worker loop: {str(e)}")
            import traceback
            traceback.print_exc()
            # Continue processing despite errors

if __name__ == '__main__':
    main()