// ===== DOM Elements =====
const sidebar = document.getElementById('sidebar');
const mobileMenuBtn = document.getElementById('mobileMenuBtn');
const settingsToggle = document.getElementById('settingsToggle');
const settingsPanel = document.getElementById('settingsPanel');
const closeSettings = document.getElementById('closeSettings');
const statusIndicator = document.getElementById('statusIndicator');
const textInput = document.getElementById('textInput');
const sendButton = document.getElementById('sendButton');
const chatMessages = document.getElementById('chatMessages');
const attachBtn = document.getElementById('attachBtn');
const fileInput = document.getElementById('fileInput');
const documentList = document.getElementById('documentList');
const clearAllBtn = document.getElementById('clearAllBtn');
const clearChatBtn = document.getElementById('clearChatBtn');
const pttButton = document.getElementById('pttButton');
const voiceSelect = document.getElementById('voiceSelect');
const autoSpeakCheckbox = document.getElementById('autoSpeak');
const useRagCheckbox = document.getElementById('useRag');
const audioVisualizer = document.getElementById('audioVisualizer');
const stopButton = document.getElementById('stopButton');

// ===== State =====
let isRecording = false;
let mediaRecorder;
let audioChunks = [];
let currentAudio = null;
let isSpeaking = false;
let animationId;
let audioContext;
let analyser;
let recordingStartTime = 0;

// ===== Initialize =====
document.addEventListener('DOMContentLoaded', async () => {
    console.log('🚀 Voice Assistant initializing...');

    // Request mic permission early
    await requestMicPermission();

    await checkHealth();
    await loadVoices();
    await loadDocuments();
    setupEventListeners();

    console.log('✅ Voice Assistant ready');
});

// Request microphone permission on page load
async function requestMicPermission() {
    console.log('🎤 Checking microphone access...');

    const statusText = document.querySelector('.status-text');

    if (!navigator.mediaDevices) {
        console.error('❌ navigator.mediaDevices is undefined');
        if (statusText) statusText.textContent = 'Mic API unavailable';
        return;
    }

    if (!navigator.mediaDevices.getUserMedia) {
        console.error('❌ getUserMedia is not available');
        if (statusText) statusText.textContent = 'getUserMedia unavailable';
        return;
    }

    try {
        if (statusText) statusText.textContent = 'Requesting mic...';

        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        stream.getTracks().forEach(track => track.stop());

        console.log('✅ Microphone permission granted!');
        if (statusText) statusText.textContent = 'Ready';

        const statusDot = document.querySelector('.status-dot');
        if (statusDot) statusDot.classList.add('online');

    } catch (error) {
        console.error('❌ Microphone permission error:', error.name, error.message);

        let errorMsg = 'Mic Error';
        if (error.name === 'NotAllowedError') {
            errorMsg = 'Mic Blocked';
        } else if (error.name === 'NotFoundError') {
            errorMsg = 'No Mic Found';
        }

        if (statusText) statusText.textContent = errorMsg;
    }
}

// ===== Health Check =====
async function checkHealth() {
    try {
        const response = await fetch('/health');
        const data = await response.json();
        console.log('Backend status:', data.status);
    } catch (error) {
        console.error('Backend unreachable:', error);
        updateStatus('Offline');
    }
}

// ===== Load Voices =====
async function loadVoices() {
    try {
        const response = await fetch('/voices');
        const data = await response.json();

        if (data.voices) {
            voiceSelect.innerHTML = '';
            data.voices.forEach(voice => {
                const option = document.createElement('option');
                option.value = voice;
                option.textContent = voice;
                if (voice === 'af_heart') option.selected = true;
                voiceSelect.appendChild(option);
            });
        }
    } catch (error) {
        console.error('Failed to load voices:', error);
    }
}

// ===== Load Documents =====
async function loadDocuments() {
    try {
        const response = await fetch('/files');
        const data = await response.json();
        renderDocuments(data.documents || []);
    } catch (error) {
        console.error('Failed to load documents:', error);
    }
}

function renderDocuments(documents) {
    documentList.innerHTML = '';

    if (documents.length === 0) {
        documentList.innerHTML = '<div class="doc-meta">No documents indexed.</div>';
        return;
    }

    documents.forEach(doc => {
        const docItem = document.createElement('div');
        docItem.className = 'doc-item';
        docItem.innerHTML = `
            <div class="message-avatar"><i class="ph-fill ph-file-text"></i></div>
            <div class="doc-info">
                <div class="doc-name" title="${doc.file_name}">${doc.file_name}</div>
                <div class="doc-meta">${doc.total_chunks} chunks • ${doc.file_type}</div>
            </div>
            <button class="action-btn" onclick="deleteDoc('${doc.file_name}')">
                <i class="ph ph-trash"></i>
            </button>
        `;
        documentList.appendChild(docItem);
    });
}

// ===== Event Listeners =====
function setupEventListeners() {
    // Mobile menu toggle
    mobileMenuBtn.addEventListener('click', () => {
        sidebar.classList.toggle('open');
    });

    // Settings toggle
    settingsToggle.addEventListener('click', () => {
        settingsPanel.classList.add('open');
    });

    closeSettings.addEventListener('click', () => {
        settingsPanel.classList.remove('open');
    });

    // Voice record - push to talk (mouse/touch)
    pttButton.addEventListener('mousedown', startRecording);
    pttButton.addEventListener('touchstart', (e) => {
        e.preventDefault();
        startRecording();
    });

    window.addEventListener('mouseup', stopRecording);
    window.addEventListener('touchend', stopRecording);

    // Voice record - spacebar support
    let spacebarPressed = false;
    window.addEventListener('keydown', (e) => {
        // Only trigger if spacebar and text input is not focused
        if (e.key === ' ' || e.code === 'Space') {
            const isTextInputFocused = document.activeElement === textInput;
            if (!isTextInputFocused && !spacebarPressed && !isRecording) {
                e.preventDefault();
                spacebarPressed = true;
                startRecording();
            }
        }
    });

    window.addEventListener('keyup', (e) => {
        if (e.key === ' ' || e.code === 'Space') {
            if (spacebarPressed && isRecording) {
                e.preventDefault();
                stopRecording();
            }
            spacebarPressed = false;
        }
    });

    // Text input - Enter to send, prevent spacebar from starting recording when focused
    textInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            sendTextMessage();
        }
        // Prevent spacebar from triggering recording when typing
        if (e.key === ' ' || e.code === 'Space') {
            spacebarPressed = false;
        }
    });
    sendButton.addEventListener('click', sendTextMessage);

    // File upload
    if (attachBtn && fileInput) {
        attachBtn.addEventListener('click', (e) => {
            e.preventDefault();
            e.stopPropagation();
            attachBtn.style.transform = 'scale(0.9)';
            setTimeout(() => attachBtn.style.transform = 'scale(1)', 100);
            setTimeout(() => fileInput.click(), 0);
        });
    }

    fileInput.addEventListener('change', handleFileSelect);

    // Clear all
    clearAllBtn.addEventListener('click', clearAllHistory);

    // Clear chat only (keep documents)
    if (clearChatBtn) {
        clearChatBtn.addEventListener('click', clearChatOnly);
    }

    // Stop speech button
    if (stopButton) {
        stopButton.addEventListener('click', stopAudio);
    }
}

// ===== Recording Functions =====
async function startRecording() {
    if (isRecording) return;

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        alert("Microphone Not Supported");
        return;
    }

    try {
        // Request audio with better quality settings
        const stream = await navigator.mediaDevices.getUserMedia({
            audio: {
                echoCancellation: true,
                noiseSuppression: true,
                autoGainControl: true,
                sampleRate: 44100
            }
        });

        // Check if MediaRecorder supports the mime type
        let options = { mimeType: 'audio/webm' };
        if (!MediaRecorder.isTypeSupported('audio/webm')) {
            if (MediaRecorder.isTypeSupported('audio/webm;codecs=opus')) {
                options.mimeType = 'audio/webm;codecs=opus';
            } else if (MediaRecorder.isTypeSupported('audio/ogg')) {
                options.mimeType = 'audio/ogg';
            } else {
                options = {}; // Use default
            }
        }

        mediaRecorder = new MediaRecorder(stream, options);
        audioChunks = [];

        mediaRecorder.ondataavailable = (event) => {
            if (event.data && event.data.size > 0) {
                audioChunks.push(event.data);
            }
        };

        mediaRecorder.onstop = sendAudioData;

        mediaRecorder.onerror = (event) => {
            console.error('MediaRecorder error:', event.error);
            addMessage('assistant', 'Recording error occurred. Please try again.');
            stopRecording();
        };

        mediaRecorder.start(100); // Collect data every 100ms
        isRecording = true;
        recordingStartTime = Date.now();

        // Update UI
        pttButton.classList.add('recording');
        if (audioVisualizer) {
            audioVisualizer.classList.add('active');
        }

        const statusDot = statusIndicator.querySelector('.status-dot');
        const statusText = statusIndicator.querySelector('.status-text');
        if (statusDot) statusDot.classList.remove('online');
        if (statusText) statusText.textContent = 'Listening...';

        // Start audio visualization
        startVisualization(stream);

        console.log('✅ Recording started');

    } catch (error) {
        console.error('Failed to start recording:', error);
        let errorMsg = 'Microphone error: ';
        if (error.name === 'NotAllowedError') {
            errorMsg += 'Microphone permission denied. Please allow microphone access.';
        } else if (error.name === 'NotFoundError') {
            errorMsg += 'No microphone found. Please connect a microphone.';
        } else {
            errorMsg += error.message || 'Unknown error';
        }
        addMessage('assistant', errorMsg);
        updateStatus('Mic Error');
    }
}

function stopRecording() {
    if (!isRecording) return;

    const recordingDuration = Date.now() - recordingStartTime;
    console.log(`Recording duration: ${recordingDuration}ms`);

    // Warn if recording was too short
    if (recordingDuration < 300) {
        console.warn('Recording too short, may not be transcribed');
    }

    try {
        if (mediaRecorder && mediaRecorder.state !== 'inactive') {
            mediaRecorder.stop();
        }
        if (mediaRecorder && mediaRecorder.stream) {
            mediaRecorder.stream.getTracks().forEach(track => track.stop());
        }
    } catch (error) {
        console.error('Error stopping recorder:', error);
    }

    isRecording = false;

    // Update UI
    pttButton.classList.remove('recording');
    if (audioVisualizer) {
        audioVisualizer.classList.remove('active');
    }

    const statusDot = statusIndicator.querySelector('.status-dot');
    const statusText = statusIndicator.querySelector('.status-text');
    if (statusDot) statusDot.classList.add('online');
    if (statusText) statusText.textContent = 'Processing...';

    // Stop visualization
    stopVisualization();

    console.log('✅ Recording stopped');
}

async function sendAudioData() {
    if (audioChunks.length === 0) {
        console.warn('No audio data to send');
        updateStatus('Ready');
        return;
    }

    // Determine the correct MIME type
    let mimeType = 'audio/webm';
    if (mediaRecorder && mediaRecorder.mimeType) {
        mimeType = mediaRecorder.mimeType;
    }

    const audioBlob = new Blob(audioChunks, { type: mimeType });

    // Check if blob has data
    if (audioBlob.size === 0) {
        console.warn('Empty audio blob');
        updateStatus('Ready');
        addMessage('assistant', 'No audio detected. Please make sure your microphone is working and try again.');
        return;
    }

    console.log(`Sending audio: ${audioBlob.size} bytes, type: ${mimeType}`);

    const formData = new FormData();
    formData.append('audio', audioBlob, 'recording.webm');

    try {
        updateStatus('Transcribing...');
        const response = await fetch('/transcribe', {
            method: 'POST',
            body: formData
        });

        if (!response.ok) {
            const errorText = await response.text();
            throw new Error(`HTTP error! status: ${response.status}, message: ${errorText}`);
        }

        const data = await response.json();
        console.log('Transcription response:', data);

        if (data.error) {
            console.error('Transcription error from server:', data.error);
            updateStatus('Error');
            addMessage('assistant', `Transcription error: ${data.error}. Please try again.`);
            return;
        }

        if (data.text && data.text.trim()) {
            console.log('Transcribed text:', data.text);
            addMessage('user', data.text);
            await getAIResponse(data.text);
        } else {
            console.warn('Empty transcription result');
            updateStatus('Ready');
            // Silent failure as requested
        }
    } catch (error) {
        console.error('Transcription error:', error);
        updateStatus('Error');
        addMessage('assistant', 'Sorry, there was an error processing your voice. Please check your microphone and try again.');
    } finally {
        // Clear audio chunks for next recording
        audioChunks = [];
    }
}

// ===== Audio Visualization =====
function startVisualization(stream) {
    if (!audioVisualizer) return;

    const ctx = audioVisualizer.getContext('2d');
    audioContext = new (window.AudioContext || window.webkitAudioContext)();
    analyser = audioContext.createAnalyser();
    const source = audioContext.createMediaStreamSource(stream);

    source.connect(analyser);
    analyser.fftSize = 64;

    const bufferLength = analyser.frequencyBinCount;
    const dataArray = new Uint8Array(bufferLength);

    function draw() {
        animationId = requestAnimationFrame(draw);

        analyser.getByteFrequencyData(dataArray);

        ctx.clearRect(0, 0, audioVisualizer.width, audioVisualizer.height);

        const barWidth = (audioVisualizer.width / bufferLength) * 2.5;
        let x = 0;

        for (let i = 0; i < bufferLength; i++) {
            const barHeight = (dataArray[i] / 255) * audioVisualizer.height;
            const alpha = dataArray[i] / 255;

            ctx.fillStyle = `rgba(255, 255, 255, ${alpha})`;
            ctx.fillRect(x, audioVisualizer.height - barHeight, barWidth, barHeight);

            x += barWidth + 2;
        }
    }

    draw();
}

function stopVisualization() {
    if (animationId) {
        cancelAnimationFrame(animationId);
    }
    if (audioContext) {
        audioContext.close();
        audioContext = null;
    }
}

// ===== Text Message =====
async function sendTextMessage() {
    const message = textInput.value.trim();
    if (!message) return;

    textInput.value = '';
    textInput.style.height = 'auto';

    addMessage('user', message);
    await getAIResponse(message);
}

// ===== Get AI Response =====
async function getAIResponse(message) {
    updateStatus('Thinking...');

    // Show typing indicator
    const typingDiv = document.createElement('div');
    typingDiv.className = 'message assistant typing-message';
    typingDiv.innerHTML = `
        <div class="message-avatar"><i class="ph-fill ph-sparkle"></i></div>
        <div class="message-content">
            <div class="message-bubble">
                <div class="typing-indicator">
                    <span></span><span></span><span></span>
                </div>
            </div>
        </div>
    `;
    chatMessages.appendChild(typingDiv);
    scrollToBottom();

    try {
        const formData = new FormData();
        formData.append('message', message);
        formData.append('use_rag', useRagCheckbox.checked);

        const response = await fetch('/chat', {
            method: 'POST',
            body: formData
        });

        const data = await response.json();

        // Remove typing indicator
        typingDiv.remove();

        // Add response message
        addMessage('assistant', data.response, data.sources);

        // Text to speech
        if (autoSpeakCheckbox.checked && data.response) {
            await speakText(data.response);
        } else {
            updateStatus('Ready');
        }

    } catch (error) {
        console.error('Chat error:', error);
        typingDiv.remove();
        addMessage('assistant', 'Sorry, I encountered an error. Please try again.');
        updateStatus('Error');
    }
}

// ===== Text to Speech with Streaming =====
let audioQueue = [];
let isPlayingQueue = false;

async function speakText(text) {
    // Stop any currently playing audio first
    stopAudio();

    if (!text.trim()) return;

    try {
        updateStatus('Speaking...');
        showStopButton();
        isSpeaking = true;
        audioQueue = [];
        isPlayingQueue = false;

        const formData = new FormData();
        formData.append('text', text);
        formData.append('voice', voiceSelect.value);

        // Use streaming endpoint
        const response = await fetch('/speak-stream', {
            method: 'POST',
            body: formData
        });

        if (!response.ok) {
            throw new Error('TTS streaming failed');
        }

        const reader = response.body.getReader();
        let buffer = new Uint8Array(0);

        // Read chunks from stream
        while (true) {
            const { done, value } = await reader.read();

            if (done) break;

            // Append new data to buffer
            const newBuffer = new Uint8Array(buffer.length + value.length);
            newBuffer.set(buffer);
            newBuffer.set(value, buffer.length);
            buffer = newBuffer;

            // Parse audio chunks (4-byte length header + audio data)
            while (buffer.length >= 4) {
                const length = new DataView(buffer.buffer, buffer.byteOffset, 4).getUint32(0);

                if (buffer.length < 4 + length) break; // Wait for more data

                // Extract audio chunk
                const audioData = buffer.slice(4, 4 + length);
                buffer = buffer.slice(4 + length);

                // Create blob and queue for playback
                const audioBlob = new Blob([audioData], { type: 'audio/wav' });
                const audioUrl = URL.createObjectURL(audioBlob);
                audioQueue.push(audioUrl);

                // Start playing if not already
                if (!isPlayingQueue) {
                    playNextInQueue();
                }
            }
        }

        // If no audio was queued (short text), mark as done
        if (audioQueue.length === 0 && !isPlayingQueue) {
            isSpeaking = false;
            hideStopButton();
            updateStatus('Ready');
        }

    } catch (error) {
        console.error('TTS streaming error:', error);
        // Fallback to non-streaming
        await speakTextFallback(text);
    }
}

function playNextInQueue() {
    if (audioQueue.length === 0) {
        isPlayingQueue = false;
        if (!isSpeaking) {
            hideStopButton();
            updateStatus('Ready');
        }
        return;
    }

    isPlayingQueue = true;
    const audioUrl = audioQueue.shift();
    currentAudio = new Audio(audioUrl);

    currentAudio.onended = () => {
        URL.revokeObjectURL(audioUrl);
        currentAudio = null;

        if (audioQueue.length > 0) {
            playNextInQueue();
        } else {
            isPlayingQueue = false;
            isSpeaking = false;
            hideStopButton();
            updateStatus('Ready');
        }
    };

    currentAudio.onerror = () => {
        URL.revokeObjectURL(audioUrl);
        currentAudio = null;
        playNextInQueue(); // Try next chunk
    };

    currentAudio.play().catch(err => {
        console.error('Audio play error:', err);
        playNextInQueue();
    });
}

// Fallback to non-streaming TTS
async function speakTextFallback(text) {
    try {
        const formData = new FormData();
        formData.append('text', text);
        formData.append('voice', voiceSelect.value);

        const response = await fetch('/speak', {
            method: 'POST',
            body: formData
        });

        if (response.ok) {
            const audioBlob = await response.blob();
            const audioUrl = URL.createObjectURL(audioBlob);

            currentAudio = new Audio(audioUrl);
            isSpeaking = true;

            currentAudio.onended = () => {
                isSpeaking = false;
                currentAudio = null;
                hideStopButton();
                updateStatus('Ready');
                URL.revokeObjectURL(audioUrl);
            };

            await currentAudio.play();
        }
    } catch (error) {
        console.error('TTS fallback error:', error);
        isSpeaking = false;
        hideStopButton();
        updateStatus('Ready');
    }
}

function stopAudio() {
    if (currentAudio) {
        currentAudio.pause();
        currentAudio.currentTime = 0;
        currentAudio = null;
    }
    isSpeaking = false;
    hideStopButton();
    updateStatus('Ready');
}

// Show/hide stop button
function showStopButton() {
    if (stopButton) stopButton.classList.remove('hidden');
}

function hideStopButton() {
    if (stopButton) stopButton.classList.add('hidden');
}

// ===== Add Message to Chat =====
function addMessage(role, content, sources = []) {
    // Remove welcome state if present
    const welcomeState = document.querySelector('.welcome-state');
    if (welcomeState) {
        welcomeState.remove();
    }

    const messageDiv = document.createElement('div');
    messageDiv.className = `message ${role}`;

    let sourcesHtml = '';
    if (sources && sources.length > 0) {
        sourcesHtml = `
            <div class="message-sources">
                ${sources.map(s => `<span class="source-tag">${s}</span>`).join('')}
            </div>
        `;
    }

    messageDiv.innerHTML = `
        <div class="message-avatar">${role === 'user' ? '<i class="ph-fill ph-user"></i>' : '<i class="ph-fill ph-sparkle"></i>'}</div>
        <div class="message-content">
            <div class="message-bubble">${escapeHtml(content)}</div>
            ${sourcesHtml}
        </div>
    `;

    chatMessages.appendChild(messageDiv);
    scrollToBottom();
}

// ===== Utility Functions =====
function scrollToBottom() {
    chatMessages.scrollTop = chatMessages.scrollHeight;
}

function updateStatus(text) {
    const statusText = document.querySelector('.status-text');
    if (statusText) statusText.textContent = text;
}

function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
}

// ===== File Upload =====
function handleFileSelect(e) {
    const files = e.target.files;
    uploadFiles(files);
    fileInput.value = '';
}

async function uploadFiles(files) {
    if (!files || files.length === 0) return;

    updateStatus('Uploading...');

    // Upload files one at a time (backend expects single file)
    for (let i = 0; i < files.length; i++) {
        const formData = new FormData();
        formData.append('file', files[i]);  // Backend expects 'file' not 'files'

        try {
            const response = await fetch('/upload', {
                method: 'POST',
                body: formData
            });

            const data = await response.json();
            console.log('Upload result:', data);

        } catch (error) {
            console.error('Upload error:', error);
            updateStatus('Upload Error');
            return;
        }
    }

    await loadDocuments();
    updateStatus('Ready');
}

// ===== Delete Document =====
window.deleteDoc = async function (fileName) {
    if (!confirm(`Delete "${fileName}"?`)) return;

    try {
        await fetch(`/files/${fileName}`, {
            method: 'DELETE'
        });
        await loadDocuments();
    } catch (error) {
        console.error('Delete error:', error);
    }
};

// ===== Clear All History =====
async function clearAllHistory() {
    if (!confirm('Clear all chat history and documents?')) return;

    try {
        await fetch('/clear', { method: 'POST' });
        await loadDocuments();

        // Clear chat messages
        chatMessages.innerHTML = `
            <div class="welcome-state">
                <div class="brand-icon">
                    <i class="ph-fill ph-sparkle"></i>
                </div>
                <h1>How can I help you today?</h1>
                <p>Upload a document to get started or just start talking.</p>
            </div>
        `;

        updateStatus('Cleared');
        setTimeout(() => updateStatus('Ready'), 2000);

    } catch (error) {
        console.error('Clear error:', error);
    }
}

// ===== Clear Chat Only (Keep Documents) =====
async function clearChatOnly() {
    if (!confirm('Clear chat history? (Documents will be kept)')) return;

    try {
        await fetch('/clear-chat', { method: 'POST' });

        // Clear chat messages
        chatMessages.innerHTML = `
            <div class="welcome-state">
                <div class="brand-icon">
                    <i class="ph-fill ph-sparkle"></i>
                </div>
                <h1>Chat cleared!</h1>
                <p>Your documents are still indexed. Start a new conversation.</p>
            </div>
        `;

        updateStatus('Chat Cleared');
        setTimeout(() => updateStatus('Ready'), 2000);

    } catch (error) {
        console.error('Clear chat error:', error);
    }
}
