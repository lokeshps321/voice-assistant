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
const voiceToggle = document.getElementById('voiceToggle');
const useRagCheckbox = document.getElementById('useRag');
const useWebCheckbox = document.getElementById('useWeb');
const audioVisualizer = document.getElementById('audioVisualizer');
const stopButton = document.getElementById('stopButton');
const connectorList = document.getElementById('connectorList');
const connectorSelect = document.getElementById('connectorSelect');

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
let currentChatId = localStorage.getItem('currentChatId') || '';
let currentMessages = [];
const UI_COLLAPSE_AFTER = 12;

// ===== Initialize =====
document.addEventListener('DOMContentLoaded', async () => {
    console.log(' Voice Assistant initializing...');

    // Request mic permission early
    await requestMicPermission();

    await checkHealth();
    await loadVoices();
    await loadDocuments();
    setupEventListeners();
    syncVoiceToggle(localStorage.getItem('voiceReplies') === 'on');
    if (useWebCheckbox) {
        const savedWeb = localStorage.getItem('webSearch');
        useWebCheckbox.checked = savedWeb !== 'off';
        useWebCheckbox.addEventListener('change', () => {
            localStorage.setItem('webSearch', useWebCheckbox.checked ? 'on' : 'off');
        });
    }
    await initChats();
    await loadConnectors();
    setupConnectors();

    console.log(' Voice Assistant ready');
});

// Request microphone permission on page load
async function requestMicPermission() {
    console.log(' Checking microphone access...');

    const statusText = document.querySelector('.status-text');

    if (!navigator.mediaDevices) {
        console.error(' navigator.mediaDevices is undefined');
        if (statusText) statusText.textContent = 'Mic API unavailable';
        return;
    }

    if (!navigator.mediaDevices.getUserMedia) {
        console.error(' getUserMedia is not available');
        if (statusText) statusText.textContent = 'getUserMedia unavailable';
        return;
    }

    try {
        if (statusText) statusText.textContent = 'Requesting mic...';

        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        stream.getTracks().forEach(track => track.stop());

        console.log(' Microphone permission granted!');
        if (statusText) statusText.textContent = 'Ready';

        const statusDot = document.querySelector('.status-dot');
        if (statusDot) statusDot.classList.add('online');

    } catch (error) {
        console.error(' Microphone permission error:', error.name, error.message);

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
                // Default comes from the server (config.TTS_VOICE) rather than
                // a hardcoded voice name, so it survives provider changes.
                if (voice === data.default) option.selected = true;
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

    if (voiceToggle) {
        voiceToggle.addEventListener('click', () => {
            syncVoiceToggle(!autoSpeakCheckbox.checked);
        });
    }
    if (autoSpeakCheckbox) {
        autoSpeakCheckbox.addEventListener('change', () => {
            syncVoiceToggle(autoSpeakCheckbox.checked);
        });
    }

    const newChatBtn = document.getElementById('newChatBtn');
    if (newChatBtn) {
        newChatBtn.addEventListener('click', () => startNewChat());
    }
}

function syncVoiceToggle(enabled) {
    if (autoSpeakCheckbox) autoSpeakCheckbox.checked = enabled;
    localStorage.setItem('voiceReplies', enabled ? 'on' : 'off');
    if (!voiceToggle) return;
    voiceToggle.classList.toggle('on', enabled);
    voiceToggle.setAttribute('aria-pressed', enabled ? 'true' : 'false');
    voiceToggle.title = enabled ? 'Voice replies on' : 'Voice replies off';
    const icon = voiceToggle.querySelector('i');
    const label = voiceToggle.querySelector('.voice-toggle-label');
    if (icon) icon.className = enabled ? 'ph-fill ph-speaker-high' : 'ph ph-speaker-slash';
    if (label) label.textContent = enabled ? 'Voice on' : 'Voice off';
    if (!enabled) stopAudio();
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

        console.log(' Recording started');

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

    console.log(' Recording stopped');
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
    updateStatus(useWebCheckbox && useWebCheckbox.checked ? 'Searching...' : 'Thinking...');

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
        formData.append('use_web', useWebCheckbox ? useWebCheckbox.checked : true);
        if (currentChatId) formData.append('chat_id', currentChatId);

        const response = await fetch('/chat', {
            method: 'POST',
            body: formData
        });

        const data = await response.json();

        // Remove typing indicator
        typingDiv.remove();

        if (data.chat_id) {
            currentChatId = data.chat_id;
            localStorage.setItem('currentChatId', currentChatId);
        }
        if (data.title) setHeaderTitle(data.title);
        addMessage('assistant', data.response, data.sources, data.display, { live: true });
        await loadChatList();
        if (data.agent) loadConnectors();

        if (autoSpeakCheckbox.checked && data.response) {
            await speakText(spokenText(data.response));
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

        const formData = new FormData();
        formData.append('text', text);
        formData.append('voice', voiceSelect.value);

        // Use simple /speak endpoint for reliability
        const response = await fetch('/speak', {
            method: 'POST',
            body: formData
        });

        if (!response.ok) {
            throw new Error('TTS failed: ' + response.status);
        }

        const audioBlob = await response.blob();

        if (audioBlob.size === 0) {
            console.warn('Empty audio response');
            isSpeaking = false;
            hideStopButton();
            updateStatus('Ready');
            return;
        }

        const audioUrl = URL.createObjectURL(audioBlob);
        currentAudio = new Audio(audioUrl);

        currentAudio.onended = () => {
            isSpeaking = false;
            currentAudio = null;
            hideStopButton();
            updateStatus('Ready');
            URL.revokeObjectURL(audioUrl);
        };

        currentAudio.onerror = (e) => {
            console.error('Audio playback error:', e);
            isSpeaking = false;
            currentAudio = null;
            hideStopButton();
            updateStatus('Ready');
            URL.revokeObjectURL(audioUrl);
        };

        await currentAudio.play();

    } catch (error) {
        console.error('TTS error:', error);
        isSpeaking = false;
        hideStopButton();
        updateStatus('Ready');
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
    // Clear any queued audio
    audioQueue = [];
    isPlayingQueue = false;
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

async function initChats() {
    await loadChatList();
    if (currentChatId) {
        const ok = await openChat(currentChatId);
        if (ok) return;
    }
    await startNewChat();
}

async function loadChatList() {
    try {
        const response = await fetch('/chats');
        const data = await response.json();
        renderChatList(data.chats || []);
    } catch (error) {
        console.error('Failed to load chats:', error);
    }
}

function renderChatList(chats) {
    const list = document.getElementById('chatList');
    if (!list) return;
    if (!chats.length) {
        list.innerHTML = '<div class="doc-meta">No chats yet.</div>';
        return;
    }
    list.innerHTML = chats.map(chat => `
        <div class="chat-item ${chat.id === currentChatId ? 'active' : ''}" data-id="${chat.id}">
            <span class="chat-item-title">${escapeHtml(chat.title || 'New chat')}</span>
            <button class="chat-item-delete" type="button" data-delete="${chat.id}" title="Delete chat">
                <i class="ph ph-trash"></i>
            </button>
        </div>
    `).join('');
    list.querySelectorAll('.chat-item').forEach(item => {
        item.addEventListener('click', (event) => {
            if (event.target.closest('[data-delete]')) return;
            openChat(item.dataset.id);
        });
    });
    list.querySelectorAll('[data-delete]').forEach(button => {
        button.addEventListener('click', (event) => {
            event.stopPropagation();
            deleteChat(button.getAttribute('data-delete'));
        });
    });
}

async function startNewChat() {
    try {
        const response = await fetch('/chats', { method: 'POST' });
        const chat = await response.json();
        currentChatId = chat.id;
        currentMessages = [];
        localStorage.setItem('currentChatId', currentChatId);
        setHeaderTitle(chat.title || 'New chat');
        showWelcome();
        await loadChatList();
    } catch (error) {
        console.error('Failed to start chat:', error);
    }
}

async function openChat(chatId) {
    try {
        const response = await fetch(`/chats/${chatId}`);
        if (!response.ok) return false;
        const chat = await response.json();
        currentChatId = chat.id;
        localStorage.setItem('currentChatId', currentChatId);
        currentMessages = chat.messages || [];
        setHeaderTitle(chat.title || 'Chat');
        renderTranscript(currentMessages);
        await loadChatList();
        return true;
    } catch (error) {
        console.error('Failed to open chat:', error);
        return false;
    }
}

async function deleteChat(chatId) {
    if (!confirm('Delete this chat and its memory?')) return;
    try {
        await fetch(`/chats/${chatId}`, { method: 'DELETE' });
        if (chatId === currentChatId) {
            currentChatId = '';
            localStorage.removeItem('currentChatId');
            await startNewChat();
        } else {
            await loadChatList();
        }
    } catch (error) {
        console.error('Failed to delete chat:', error);
    }
}

function setHeaderTitle(title) {
    const header = document.getElementById('headerTitle');
    if (header) header.textContent = title || 'Chat';
}

function showWelcome() {
    chatMessages.innerHTML = `
        <div class="welcome-state">
            <div class="brand-icon">
                <i class="ph-fill ph-sparkle"></i>
            </div>
            <h1>How can I help you today?</h1>
            <p>Ask anything. Upload a document if you want answers from your files.</p>
        </div>
    `;
}

function renderTranscript(messages) {
    chatMessages.innerHTML = '';
    if (!messages.length) {
        showWelcome();
        return;
    }
    messages.forEach(item => {
        addMessage(item.role, item.content, item.sources || [], item.display || null, { fromStore: true });
    });
}

function maybeCollapseMessages() {
    const expanded = document.getElementById('earlierWrap') && !document.getElementById('earlierWrap').hidden;
    if (expanded) return;

    const oldWrap = document.getElementById('earlierWrap');
    const oldBtn = document.getElementById('earlierToggle');
    if (oldWrap) {
        while (oldWrap.firstChild) {
            chatMessages.insertBefore(oldWrap.firstChild, oldWrap);
        }
        oldWrap.remove();
    }
    if (oldBtn) oldBtn.remove();

    const nodes = [...chatMessages.querySelectorAll('.message:not(.typing-message)')];
    if (nodes.length <= UI_COLLAPSE_AFTER) return;

    const hideCount = nodes.length - UI_COLLAPSE_AFTER;
    const wrap = document.createElement('div');
    wrap.id = 'earlierWrap';
    wrap.hidden = true;
    nodes.slice(0, hideCount).forEach(node => wrap.appendChild(node));

    const button = document.createElement('button');
    button.id = 'earlierToggle';
    button.className = 'earlier-toggle';
    button.type = 'button';
    button.textContent = `Show ${hideCount} earlier messages`;
    button.addEventListener('click', () => {
        wrap.hidden = !wrap.hidden;
        button.textContent = wrap.hidden
            ? `Show ${hideCount} earlier messages`
            : 'Hide earlier messages';
    });

    chatMessages.insertBefore(wrap, chatMessages.firstChild);
    chatMessages.insertBefore(button, wrap.nextSibling);
}

// ===== Add Message to Chat =====
function addMessage(role, content, sources = [], display = null, options = {}) {
    const welcomeState = document.querySelector('.welcome-state');
    if (welcomeState) {
        welcomeState.remove();
    }
    if (!options.fromStore) {
        currentMessages.push({ role, content, sources, display });
    }

    const messageDiv = document.createElement('div');
    messageDiv.className = `message ${role}`;

    let sourcesHtml = '';
    if (sources && sources.length > 0) {
        sourcesHtml = `
            <div class="message-sources">
                ${sources.map(s => `<span class="source-tag">${escapeHtml(s)}</span>`).join('')}
            </div>
        `;
    }

    messageDiv.innerHTML = `
        <div class="message-avatar">${role === 'user' ? '<i class="ph-fill ph-user"></i>' : '<i class="ph-fill ph-sparkle"></i>'}</div>
        <div class="message-content">
            <div class="message-bubble">${renderReplyHtml(role, content, display)}</div>
            ${sourcesHtml}
        </div>
    `;

    chatMessages.appendChild(messageDiv);
    if (role === 'assistant' && display) {
        attachAgentActions(messageDiv, display, options);
    }
    if (role === 'assistant' && display && display.format === 'chart' && display.chart) {
        drawReplyChart(messageDiv.querySelector('canvas'), display.chart);
    }
    if (role === 'assistant' && display && display.format === 'diagram' && display.diagram) {
        drawReplyDiagram(messageDiv.querySelector('svg'), display.diagram);
    }
    maybeCollapseMessages();
    scrollToBottom();
}

function renderReplyHtml(role, content, display) {
    const raw = escapeHtml((display && display.text) || content || '');
    const text = role === 'assistant' ? formatInline(raw) : raw;
    if (role !== 'assistant' || !display) {
        return `<div class="reply-text">${text}</div>`;
    }

    const format = display.format || 'text';
    if (format === 'table' && display.table) {
        return `<div class="reply-text">${text}</div>${renderTableHtml(display.table)}`;
    }
    if (format === 'chart' && display.chart) {
        return `<div class="reply-text">${text}</div><div class="reply-chart-wrap"><canvas></canvas></div>`;
    }
    if (format === 'diagram' && display.diagram) {
        return `<div class="reply-text">${text}</div><div class="evidence-note"><i class="ph-fill ph-check-circle"></i> Diagram grounded in retrieved document evidence</div><div class="reply-diagram-wrap"><svg class="reply-diagram" role="img"></svg></div>`;
    }
    return `<div class="reply-text">${text}</div>`;
}

function renderTableHtml(table) {
    const headers = (table.headers || []).map(h => `<th>${escapeHtml(String(h))}</th>`).join('');
    const rows = (table.rows || []).map(row => {
        const cells = (Array.isArray(row) ? row : [row])
            .map(cell => `<td>${escapeHtml(String(cell))}</td>`)
            .join('');
        return `<tr>${cells}</tr>`;
    }).join('');
    return `<div class="reply-table-wrap"><table class="reply-table"><thead><tr>${headers}</tr></thead><tbody>${rows}</tbody></table></div>`;
}

function diagramSvgElement(name, attributes = {}) {
    const element = document.createElementNS('http://www.w3.org/2000/svg', name);
    Object.entries(attributes).forEach(([key, value]) => element.setAttribute(key, String(value)));
    return element;
}

function diagramLabelLines(label, maxLength = 18) {
    const words = String(label || '').split(/\s+/).filter(Boolean);
    const lines = [];
    let current = '';
    words.forEach(word => {
        const candidate = current ? `${current} ${word}` : word;
        if (candidate.length > maxLength && current) {
            lines.push(current);
            current = word;
        } else {
            current = candidate;
        }
    });
    if (current) lines.push(current);
    return lines.slice(0, 3);
}

function drawReplyDiagram(svg, diagram) {
    if (!svg || !diagram || !Array.isArray(diagram.nodes)) return;
    const nodes = diagram.nodes;
    const edges = Array.isArray(diagram.edges) ? diagram.edges : [];
    const nodeById = new Map(nodes.map(node => [node.id, node]));
    const incoming = new Map(nodes.map(node => [node.id, 0]));
    const outgoing = new Map(nodes.map(node => [node.id, []]));
    edges.forEach(edge => {
        if (!nodeById.has(edge.from) || !nodeById.has(edge.to)) return;
        incoming.set(edge.to, (incoming.get(edge.to) || 0) + 1);
        outgoing.get(edge.from).push(edge.to);
    });

    // Layer a directed acyclic graph from its roots. Nodes in a cycle simply
    // fall into the first layer, which still produces a readable safe render.
    const level = new Map();
    const queue = nodes.filter(node => incoming.get(node.id) === 0).map(node => node.id);
    queue.forEach(id => level.set(id, 0));
    while (queue.length) {
        const current = queue.shift();
        const currentLevel = level.get(current) || 0;
        (outgoing.get(current) || []).forEach(next => {
            level.set(next, Math.max(level.get(next) || 0, currentLevel + 1));
            incoming.set(next, (incoming.get(next) || 0) - 1);
            if (incoming.get(next) === 0) queue.push(next);
        });
    }
    nodes.forEach(node => {
        if (!level.has(node.id)) level.set(node.id, 0);
    });

    const layers = new Map();
    nodes.forEach(node => {
        const current = level.get(node.id) || 0;
        if (!layers.has(current)) layers.set(current, []);
        layers.get(current).push(node);
    });
    const highestLevel = Math.max(...layers.keys());
    const nodeWidth = 164;
    const nodeHeight = 64;
    const xGap = 92;
    const yGap = 34;
    const margin = 34;
    const widestLayer = Math.max(...[...layers.values()].map(items => items.length));
    const width = margin * 2 + (highestLevel + 1) * nodeWidth + highestLevel * xGap;
    const height = Math.max(150, margin * 2 + widestLayer * nodeHeight + Math.max(0, widestLayer - 1) * yGap + 26);
    const positions = new Map();
    [...layers.entries()].forEach(([layer, items]) => {
        const occupied = items.length * nodeHeight + Math.max(0, items.length - 1) * yGap;
        const offsetY = Math.max(margin + 18, (height - occupied) / 2);
        items.forEach((node, index) => {
            positions.set(node.id, {
                x: margin + layer * (nodeWidth + xGap),
                y: offsetY + index * (nodeHeight + yGap),
            });
        });
    });

    svg.replaceChildren();
    svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
    svg.setAttribute('aria-label', diagram.title || 'Evidence-grounded diagram');
    const defs = diagramSvgElement('defs');
    const marker = diagramSvgElement('marker', {
        id: 'diagram-arrow', viewBox: '0 0 10 10', refX: 8, refY: 5,
        markerWidth: 6, markerHeight: 6, orient: 'auto-start-reverse',
    });
    marker.appendChild(diagramSvgElement('path', { d: 'M 0 0 L 10 5 L 0 10 z', class: 'diagram-arrow' }));
    defs.appendChild(marker);
    svg.appendChild(defs);

    const title = diagramSvgElement('text', { x: margin, y: 20, class: 'diagram-title' });
    title.textContent = diagram.title || 'Diagram';
    svg.appendChild(title);

    edges.forEach(edge => {
        const from = positions.get(edge.from);
        const to = positions.get(edge.to);
        if (!from || !to) return;
        const startX = from.x + nodeWidth;
        const startY = from.y + nodeHeight / 2;
        const endX = to.x;
        const endY = to.y + nodeHeight / 2;
        const bend = Math.max(30, (endX - startX) / 2);
        const path = diagramSvgElement('path', {
            d: `M ${startX} ${startY} C ${startX + bend} ${startY}, ${endX - bend} ${endY}, ${endX} ${endY}`,
            class: 'diagram-edge', 'marker-end': 'url(#diagram-arrow)',
        });
        svg.appendChild(path);
        if (edge.label) {
            const edgeLabel = diagramSvgElement('text', {
                x: (startX + endX) / 2, y: (startY + endY) / 2 - 7, class: 'diagram-edge-label',
            });
            edgeLabel.textContent = String(edge.label);
            svg.appendChild(edgeLabel);
        }
    });

    nodes.forEach((node, index) => {
        const position = positions.get(node.id);
        if (!position) return;
        const group = diagramSvgElement('g', { class: `diagram-node diagram-node-${index % 5}` });
        group.appendChild(diagramSvgElement('rect', {
            x: position.x, y: position.y, width: nodeWidth, height: nodeHeight, rx: 10,
        }));
        const lines = diagramLabelLines(node.label);
        const startY = position.y + nodeHeight / 2 - ((lines.length - 1) * 8);
        lines.forEach((line, lineIndex) => {
            const text = diagramSvgElement('text', {
                x: position.x + nodeWidth / 2, y: startY + lineIndex * 16, class: 'diagram-node-label',
            });
            text.textContent = line;
            group.appendChild(text);
        });
        svg.appendChild(group);
    });
}

function chartColor(seed, alpha = 1) {
    let hash = 0;
    const text = String(seed);
    for (let i = 0; i < text.length; i++) {
        hash = ((hash << 5) - hash) + text.charCodeAt(i);
        hash |= 0;
    }
    const hue = Math.abs(hash) % 360;
    const sat = 68 + (Math.abs(hash) % 18);
    const light = 54 + (Math.abs(hash >> 8) % 14);
    return `hsla(${hue}, ${sat}%, ${light}%, ${alpha})`;
}

function paletteFor(items, alpha = 0.9) {
    return items.map((item, i) => chartColor(`${item ?? ''}-${i}`, alpha));
}

function drawReplyChart(canvas, chart) {
    if (!canvas || typeof Chart === 'undefined') return;
    const labels = chart.labels || [];
    const type = chart.type || 'bar';
    let datasets = [];

    if (Array.isArray(chart.series) && chart.series.length) {
        datasets = chart.series.map((series, i) => {
            const name = series.name || `Series ${i + 1}`;
            const color = chartColor(`${name}-${i}`);
            return {
                label: name,
                data: series.values || [],
                borderColor: color,
                backgroundColor: type === 'line'
                    ? chartColor(`${name}-${i}`, 0.18)
                    : type === 'pie'
                        ? paletteFor(labels)
                        : color,
                tension: 0.35,
                fill: type === 'line',
                pointBackgroundColor: color,
            };
        });
    } else {
        const values = chart.values || [];
        const sliceColors = paletteFor(labels.length ? labels : values);
        datasets = [{
            label: chart.title || '',
            data: values,
            backgroundColor: type === 'line' ? chartColor(chart.title || 'line', 0.18) : sliceColors,
            borderColor: type === 'line' ? chartColor(chart.title || 'line') : sliceColors,
            tension: 0.35,
            fill: type === 'line',
            pointBackgroundColor: chartColor(chart.title || 'line'),
        }];
    }

    new Chart(canvas, {
        type,
        data: { labels, datasets },
        options: {
            responsive: true,
            maintainAspectRatio: true,
            plugins: {
                legend: {
                    display: type === 'pie' || datasets.length > 1,
                    labels: { color: '#a1a1aa' },
                },
                title: {
                    display: Boolean(chart.title),
                    text: chart.title || '',
                    color: '#ffffff',
                },
            },
            scales: type === 'pie' ? {} : {
                x: { ticks: { color: '#a1a1aa' }, grid: { color: 'rgba(255,255,255,0.06)' } },
                y: { ticks: { color: '#a1a1aa' }, grid: { color: 'rgba(255,255,255,0.06)' } },
            },
        },
    });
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

function delay(ms) {
    return new Promise(resolve => setTimeout(resolve, ms));
}

async function waitForUpload(uploadId, timeoutMs = 120000, intervalMs = 2000) {
    const start = Date.now();

    while (Date.now() - start < timeoutMs) {
        await delay(intervalMs);

        try {
            const response = await fetch(`/upload-status/${uploadId}`);
            const data = await response.json();

            if (data.status === 'done') return data;
            if (data.status === 'error') {
                throw new Error(data.error || 'Upload processing failed');
            }
        } catch (error) {
            console.error('Upload status error:', error);
        }
    }

    throw new Error('Upload processing timed out');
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
            if (data.status === 'processing' && data.upload_id) {
                updateStatus('Processing...');
                await waitForUpload(data.upload_id);
            }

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
        currentChatId = '';
        localStorage.removeItem('currentChatId');
        await startNewChat();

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
        const formData = new FormData();
        if (currentChatId) formData.append('chat_id', currentChatId);
        await fetch('/clear-chat', { method: 'POST', body: formData });
        currentMessages = [];
        setHeaderTitle('New chat');
        showWelcome();
        await loadChatList();

        updateStatus('Chat Cleared');
        setTimeout(() => updateStatus('Ready'), 2000);

    } catch (error) {
        console.error('Clear chat error:', error);
    }
}


// ===== Agent: connectors, login links, approvals =====

// Light formatting for agent replies: **bold** and `code` (input is already escaped).
function formatInline(escaped) {
    return escaped
        .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
        .replace(/`([^`]+)`/g, '<code>$1</code>');
}

// What the voice should say: no markdown symbols or long URLs.
function spokenText(text) {
    return (text || '')
        .replace(/\*\*|`/g, '')
        .replace(/https?:\/\/\S+/g, 'the link')
        .replace(/^\s*-\s+/gm, '');
}

function sendQuickReply(text) {
    textInput.value = text;
    sendTextMessage();
}

function openConnectPopup(url) {
    const popup = window.open(url, 'connect-service', 'width=520,height=700');
    if (!popup) window.location.href = url; // popup blocked: go there directly
}

function attachAgentActions(messageDiv, display, options = {}) {
    const content = messageDiv.querySelector('.message-content');
    if (!content) return;
    // Old cards from history are shown read-only; only the live reply is clickable.
    const live = Boolean(options.live);

    if (display.tools && display.tools.length) {
        const used = document.createElement('div');
        used.className = 'tools-used';
        used.innerHTML = `<i class="ph ph-wrench"></i> Used: ${display.tools.map(t => escapeHtml(t.replace(/^mcp_/, ''))).join(', ')}`;
        content.appendChild(used);
    }
    if (!live) return;

    if (display.connect && display.connect.url) {
        const row = document.createElement('div');
        row.className = 'agent-actions';
        const btn = document.createElement('button');
        btn.className = 'agent-btn primary';
        btn.type = 'button';
        btn.innerHTML = `<i class="ph ph-link"></i> Connect ${escapeHtml(display.connect.title || 'service')}`;
        btn.addEventListener('click', () => openConnectPopup(display.connect.url));
        row.appendChild(btn);
        content.appendChild(row);
    }

    if (display.confirm) {
        const row = document.createElement('div');
        row.className = 'agent-actions';
        const yes = document.createElement('button');
        yes.className = 'agent-btn primary';
        yes.type = 'button';
        yes.innerHTML = '<i class="ph ph-check"></i> Yes, do it';
        const no = document.createElement('button');
        no.className = 'agent-btn';
        no.type = 'button';
        no.innerHTML = '<i class="ph ph-x"></i> No';
        const answer = (text) => {
            yes.disabled = true;
            no.disabled = true;
            sendQuickReply(text);
        };
        yes.addEventListener('click', () => answer('yes'));
        no.addEventListener('click', () => answer('no'));
        row.append(yes, no);
        content.appendChild(row);
    }

    if (display.secrets && display.secrets.names && display.secrets.names.length) {
        const form = document.createElement('form');
        form.className = 'secret-form';
        form.autocomplete = 'off';
        display.secrets.names.forEach(name => {
            const label = document.createElement('label');
            label.textContent = name;
            const input = document.createElement('input');
            input.type = 'password';
            input.name = name;
            input.required = true;
            input.placeholder = 'Paste here (saved only on this computer)';
            label.appendChild(input);
            form.appendChild(label);
        });
        const save = document.createElement('button');
        save.type = 'submit';
        save.className = 'agent-btn primary';
        save.innerHTML = '<i class="ph ph-lock-key"></i> Save keys and connect';
        const note = document.createElement('div');
        note.className = 'secret-note';
        form.append(save, note);
        form.addEventListener('submit', async (e) => {
            e.preventDefault();
            save.disabled = true;
            note.textContent = 'Saving...';
            try {
                for (const input of form.querySelectorAll('input')) {
                    const fd = new FormData();
                    fd.append('name', input.name);
                    fd.append('value', input.value.trim());
                    const res = await fetch('/secrets', { method: 'POST', body: fd });
                    if (!res.ok) {
                        const err = await res.json().catch(() => ({}));
                        throw new Error(err.detail || `Could not save ${input.name}`);
                    }
                    input.value = '';
                }
                note.textContent = 'Saved.';
                sendQuickReply(`connect ${display.secrets.title}`);
            } catch (err) {
                note.textContent = err.message;
                save.disabled = false;
            }
        });
        content.appendChild(form);
    }
}

async function loadConnectors() {
    if (!connectorList) return;
    try {
        const res = await fetch('/connectors');
        const data = await res.json();
        renderConnectors(data);
    } catch (e) {
        connectorList.innerHTML = '<div class="connector-empty">Unavailable</div>';
    }
}

function renderConnectors(data) {
    const connected = data.connected || [];
    if (data.sidecar === 'down') {
        connectorList.innerHTML = '<div class="connector-empty">Agent runtime is off - start with ./start.sh</div>';
    } else if (!connected.length) {
        connectorList.innerHTML = '<div class="connector-empty">None yet</div>';
    } else {
        connectorList.innerHTML = '';
        connected.forEach(c => {
            const row = document.createElement('div');
            row.className = 'connector-item';
            const label = c.status === 'up' ? `${c.tools.length} actions`
                : c.status === 'needs_auth' ? 'needs login' : c.status;
            row.innerHTML = `
                <span class="connector-dot ${escapeHtml(c.status)}"></span>
                <span class="connector-name" title="${escapeHtml(c.error || '')}">${escapeHtml(c.title)}</span>
                <span class="connector-meta">${escapeHtml(label)}</span>
                <button class="connector-remove" type="button" title="Disconnect"><i class="ph ph-x"></i></button>`;
            row.querySelector('.connector-remove').addEventListener('click', () => {
                sendQuickReply(`disconnect ${c.name}`);
            });
            if (c.status === 'needs_auth') {
                row.querySelector('.connector-name').addEventListener('click', () => sendQuickReply(`connect ${c.name}`));
                row.classList.add('clickable');
            }
            connectorList.appendChild(row);
        });
    }
    if (connectorSelect) {
        const have = new Set(connected.map(c => c.name));
        connectorSelect.innerHTML = '<option value="">+ Connect a service…</option>' +
            (data.available || []).filter(a => !have.has(a.key))
                .map(a => `<option value="${escapeHtml(a.key)}">${escapeHtml(a.title)}</option>`).join('');
    }
}

function setupConnectors() {
    if (connectorSelect) {
        connectorSelect.addEventListener('change', () => {
            const opt = connectorSelect.selectedOptions[0];
            if (!connectorSelect.value) return;
            sendQuickReply(`connect ${opt.textContent}`);
            connectorSelect.value = '';
        });
    }
    // The login popup reports back here when the service is connected.
    window.addEventListener('message', async (event) => {
        if (event.origin !== window.location.origin) return;
        const msg = event.data || {};
        if (msg.type !== 'connector') return;
        const text = msg.ok
            ? `${msg.title} is connected. ${msg.detail}`
            : `${msg.title} was not connected: ${msg.detail}`;
        addMessage('assistant', text, [], { format: 'text', text }, { fromStore: true });
        await loadConnectors();
        if (autoSpeakCheckbox.checked) await speakText(spokenText(text));
    });
}
