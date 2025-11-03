#!/usr/bin/env python3

from flask import Flask, request, jsonify, send_file
import redis
import jsonpickle
import hashlib
import base64
import os
import sys
import io
from minio import Minio
from minio.error import S3Error

app = Flask(__name__)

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

# Ensure buckets exist
def ensure_buckets():
    try:
        if not minioClient.bucket_exists("queue"):
            minioClient.make_bucket("queue")
            print("Created 'queue' bucket", file=sys.stderr)
        if not minioClient.bucket_exists("output"):
            minioClient.make_bucket("output")
            print("Created 'output' bucket", file=sys.stderr)
    except S3Error as e:
        print(f"Error creating buckets: {e}", file=sys.stderr)

ensure_buckets()

##
## Logging support
##
def log_info(message):
    print(f"INFO: {message}", file=sys.stdout)
    sys.stdout.flush()
    try:
        redisClient.lpush('logging', f"rest-server INFO: {message}")
    except Exception as e:
        print(f"Failed to log to Redis: {e}", file=sys.stderr)

def log_debug(message):
    print(f"DEBUG: {message}", file=sys.stdout)
    sys.stdout.flush()
    try:
        redisClient.lpush('logging', f"rest-server DEBUG: {message}")
    except Exception as e:
        print(f"Failed to log to Redis: {e}", file=sys.stderr)

##
## Routes
##

@app.route('/', methods=['GET'])
def hello():
    return '<h1>Music Separation Server</h1><p>Use a valid endpoint</p>'

@app.route('/apiv1/separate', methods=['POST'])
def separate():
    """
    Accepts base64-encoded MP3, stores in MinIO, queues work to Redis
    Expected JSON: {"mp3": "base64data", "callback": {"url": "...", "data": {...}}}
    """
    try:
        data = request.data
        dataDict = jsonpickle.decode(data)
        
        if 'mp3' not in dataDict:
            log_info("Error: No 'mp3' field in request")
            return jsonify({"error": "Missing 'mp3' field"}), 400
        
        # Decode base64 MP3
        mp3Data = base64.b64decode(dataDict['mp3'])
        
        # Generate unique hash for this song
        songHash = hashlib.sha256(mp3Data).hexdigest()[:56]  # Use first 56 chars
        
        log_info(f"Received song with hash: {songHash}, size: {len(mp3Data)} bytes")
        
        # Upload MP3 to MinIO queue bucket
        mp3Stream = io.BytesIO(mp3Data)
        minioClient.put_object(
            "queue",
            f"{songHash}.mp3",
            mp3Stream,
            length=len(mp3Data),
            content_type="audio/mpeg"
        )
        
        log_info(f"Uploaded {songHash}.mp3 to MinIO queue bucket")
        
        # Prepare work message for worker
        workMessage = {
            "hash": songHash,
            "callback": dataDict.get("callback", None)
        }
        
        # Queue work to Redis
        redisClient.lpush("toWorker", jsonpickle.encode(workMessage))
        
        log_info(f"Queued work for song {songHash}")
        
        return jsonify({
            "hash": songHash,
            "reason": "Song enqueued for separation"
        }), 200
        
    except Exception as e:
        log_info(f"Error in /apiv1/separate: {str(e)}")
        return jsonify({"error": str(e)}), 500

@app.route('/apiv1/queue', methods=['GET'])
def queue():
    """
    Returns list of song hashes currently in the queue
    """
    try:
        # Get all items from toWorker queue (without removing them)
        queueLength = redisClient.llen("toWorker")
        queueItems = []
        
        for i in range(queueLength):
            item = redisClient.lindex("toWorker", i)
            if item:
                try:
                    workData = jsonpickle.decode(item)
                    queueItems.append(workData.get("hash", "unknown"))
                except:
                    queueItems.append("unknown")
        
        log_debug(f"Queue check: {len(queueItems)} items")
        
        return jsonify({"queue": queueItems}), 200
        
    except Exception as e:
        log_info(f"Error in /apiv1/queue: {str(e)}")
        return jsonify({"error": str(e)}), 500

@app.route('/apiv1/track/<songhash>/<track>', methods=['GET'])
def get_track(songhash, track):
    """
    Download a separated track from MinIO
    Track can be: vocals.mp3, drums.mp3, bass.mp3, other.mp3
    """
    try:
        # Validate track name
        valid_tracks = ['vocals.mp3', 'drums.mp3', 'bass.mp3', 'other.mp3']
        if track not in valid_tracks:
            return jsonify({"error": f"Invalid track. Must be one of: {valid_tracks}"}), 400
        
        objectName = f"{songhash}-{track}"
        
        log_debug(f"Downloading track: {objectName}")
        
        # Get object from MinIO
        response = minioClient.get_object("output", objectName)
        data = response.read()
        response.close()
        response.release_conn()
        
        log_info(f"Successfully retrieved {objectName}")
        
        # Return as downloadable file
        return send_file(
            io.BytesIO(data),
            mimetype='audio/mpeg',
            as_attachment=True,
            download_name=track
        )
        
    except S3Error as e:
        if e.code == 'NoSuchKey':
            log_info(f"Track not found: {songhash}-{track}")
            return jsonify({"error": "Track not found. Processing may not be complete."}), 404
        log_info(f"MinIO error in /apiv1/track: {str(e)}")
        return jsonify({"error": str(e)}), 500
    except Exception as e:
        log_info(f"Error in /apiv1/track: {str(e)}")
        return jsonify({"error": str(e)}), 500

@app.route('/apiv1/remove/<songhash>/<track>', methods=['GET', 'DELETE'])
def remove_track(songhash, track):
    """
    Remove a track from MinIO output bucket
    """
    try:
        objectName = f"{songhash}-{track}"
        
        log_info(f"Removing track: {objectName}")
        
        # Remove from MinIO
        minioClient.remove_object("output", objectName)
        
        log_info(f"Successfully removed {objectName}")
        
        return jsonify({
            "status": "success",
            "message": f"Removed {track} for song {songhash}"
        }), 200
        
    except S3Error as e:
        log_info(f"MinIO error in /apiv1/remove: {str(e)}")
        return jsonify({"error": str(e)}), 500
    except Exception as e:
        log_info(f"Error in /apiv1/remove: {str(e)}")
        return jsonify({"error": str(e)}), 500

##
## Main
##
if __name__ == '__main__':
    log_info("REST server starting...")
    log_info(f"Redis: {redisHost}:{redisPort}")
    log_info(f"MinIO: {minioHost}")
    
    app.run(host='0.0.0.0', port=5000, debug=True)