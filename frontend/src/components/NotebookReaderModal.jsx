import React, { useState, useEffect, useCallback, useRef } from 'react';
import { 
  X, 
  ChevronLeft, 
  ChevronRight, 
  Download, 
  FileText, 
  Image as ImageIcon, 
  Save, 
  Trash2, 
  Plus, 
  Sparkles, 
  BookOpen, 
  Copy, 
  Check, 
  Edit3, 
  UploadCloud, 
  Loader2, 
  Columns2, 
  Eye, 
  Maximize2, 
  Bot, 
  MessageSquare,
  Link2,
  Compass,
  Code2
} from 'lucide-react';
import { api } from '../services/api';
import NotebookChatDrawer from './NotebookChatDrawer';
import NoteContentRenderer from './NoteContentRenderer';

export default function NotebookReaderModal({ 
  notebookId, 
  initialPageIndex = 0,
  onClose, 
  onNotebookUpdated, 
  onSwitchNotebook,
  showToast 
}) {
  const [notebook, setNotebook] = useState(null);
  const [loading, setLoading] = useState(true);
  const [addingPages, setAddingPages] = useState(false);
  const [uploadProgress, setUploadProgress] = useState('');
  const [activePageIndex, setActivePageIndex] = useState(initialPageIndex || 0);
  const [savingPage, setSavingPage] = useState(false);
  const [copied, setCopied] = useState(false);
  const [downloadingPdf, setDownloadingPdf] = useState(false);
  const [downloadingMd, setDownloadingMd] = useState(false);
  const [relatedNotebooks, setRelatedNotebooks] = useState([]);
  const [citationFlash, setCitationFlash] = useState(initialPageIndex !== 0);

  useEffect(() => {
    if (initialPageIndex !== 0) {
      setCitationFlash(true);
      const timer = setTimeout(() => setCitationFlash(false), 5000);
      return () => clearTimeout(timer);
    }
  }, [initialPageIndex]);

  // 3-Way View Layout: 'split' | 'notes' | 'photo'
  const [viewLayout, setViewLayout] = useState('split');
  
  // AI Grounded RAG Chat Drawer Toggle & Expand
  const [showChatDrawer, setShowChatDrawer] = useState(false);
  const [isChatExpanded, setIsChatExpanded] = useState(false);

  // Active page editing state
  const [pageTitle, setPageTitle] = useState('');
  const [pageContent, setPageContent] = useState('');
  const [pageViewMode, setPageViewMode] = useState('preview'); // 'edit' | 'preview'
  const uploadInputRef = useRef(null);
  const onCloseRef = useRef(onClose);
  const showToastRef = useRef(showToast);
  useEffect(() => {
    onCloseRef.current = onClose;
    showToastRef.current = showToast;
  }, [onClose, showToast]);

  // Fetch full notebook with all pages
  const fetchNotebook = useCallback(async (targetPageIndex = null) => {
    try {
      const res = await api.getNotebookById(notebookId);
      const nb = res.notebook;
      setNotebook(nb);
      if (nb.pages && nb.pages.length > 0) {
        const idx = targetPageIndex !== null ? targetPageIndex : (initialPageIndex || 0);
        const safeIdx = Math.min(idx, nb.pages.length - 1);
        const p = nb.pages[safeIdx] || nb.pages[0];
        setPageTitle(p.title || `Page ${p.page_number}`);
        setPageContent(p.content || p.extracted_text || '');
        setActivePageIndex(safeIdx);
      }
    } catch (err) {
      if (showToastRef.current) showToastRef.current(err.message || 'Failed to load notebook.', 'error');
      if (onCloseRef.current) onCloseRef.current();
    } finally {
      setLoading(false);
    }
  }, [notebookId, initialPageIndex]);

  useEffect(() => {
    fetchNotebook();
  }, [fetchNotebook]);

  // Fetch cross-notebook semantic links
  useEffect(() => {
    if (notebookId) {
      api.getRelatedNotebooks(notebookId)
        .then(res => setRelatedNotebooks(res.related_notebooks || []))
        .catch(err => console.warn('Could not fetch related notebooks:', err));
    }
  }, [notebookId]);

  const activePage = notebook?.pages?.[activePageIndex] || null;
  const totalPages = notebook?.pages?.length || 0;
  const hasImage = !!activePage?.image_path;

  // If active page has no image, force notes view
  const currentLayout = hasImage ? viewLayout : 'notes';

  // Change active page
  const handleSelectPage = (index) => {
    if (!notebook?.pages || index < 0 || index >= notebook.pages.length) return;
    setActivePageIndex(index);
    const p = notebook.pages[index];
    setPageTitle(p.title || `Page ${p.page_number}`);
    setPageContent(p.content || p.extracted_text || '');
  };

  // Keyboard navigation for page flip & layout switching
  useEffect(() => {
    const handleKeyDown = (e) => {
      if (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA') return;
      if (e.key === 'ArrowLeft') {
        handleSelectPage(activePageIndex - 1);
      } else if (e.key === 'ArrowRight') {
        handleSelectPage(activePageIndex + 1);
      } else if (e.key === '1') {
        setViewLayout('notes');
      } else if (e.key === '2' && hasImage) {
        setViewLayout('split');
      } else if (e.key === '3' && hasImage) {
        setViewLayout('photo');
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [activePageIndex, notebook, hasImage]);

  // Save current page changes
  const handleSavePage = async () => {
    if (!activePage) return;
    setSavingPage(true);
    try {
      await api.updateNotebookPage(notebookId, activePage.id, {
        title: pageTitle.trim(),
        content: pageContent.trim()
      });
      if (showToast) showToast(`Page ${activePage.page_number} saved!`, 'success');
      fetchNotebook();
    } catch (err) {
      if (showToast) showToast(err.message || 'Failed to save page changes.', 'error');
    } finally {
      setSavingPage(false);
    }
  };

  // Delete current page
  const handleDeletePage = async () => {
    if (!activePage) return;
    if (totalPages <= 1) {
      if (showToast) showToast('A notebook must have at least 1 page. Delete the entire notebook instead.', 'error');
      return;
    }

    try {
      await api.deleteNotebookPage(notebookId, activePage.id);
      if (showToast) showToast(`Page ${activePage.page_number} deleted.`, 'info');
      setActivePageIndex(Math.max(0, activePageIndex - 1));
      fetchNotebook();
    } catch (err) {
      if (showToast) showToast('Failed to delete page.', 'error');
    }
  };

  // Add blank text page to notebook
  const handleAddBlankPage = async () => {
    try {
      await api.addNotebookPage(notebookId, {
        title: `Page ${totalPages + 1}`,
        content: '# New Page\nWrite additional notes here...'
      });
      if (showToast) showToast('New page added to notebook!', 'success');
      await fetchNotebook(totalPages);
    } catch (err) {
      if (showToast) showToast('Failed to add new page.', 'error');
    }
  };

  // Upload multiple new photos or PDF to append to notebook
  const handleUploadNewPages = async (e) => {
    const files = Array.from(e.target.files || []);
    if (files.length === 0) return;

    setAddingPages(true);
    const startPageIdx = totalPages;
    let totalAdded = 0;

    try {
      for (let i = 0; i < files.length; i += 1) {
        setUploadProgress(`${i + 1}/${files.length}`);
        const res = await api.addNotebookPages(notebookId, [files[i]]);
        totalAdded += res.pages ? res.pages.length : 1;
        if (res.notebook) {
          setNotebook(res.notebook);
        }
      }

      if (showToastRef.current) showToastRef.current(`Added and transcribed ${totalAdded} new page(s)!`, 'success');
      await fetchNotebook(startPageIdx);
      if (onNotebookUpdated) onNotebookUpdated();
    } catch (err) {
      console.error('[Add Pages Error]', err);
      await fetchNotebook(totalAdded > 0 ? startPageIdx : activePageIndex);
      if (totalAdded > 0 && onNotebookUpdated) onNotebookUpdated();
      if (showToastRef.current) showToastRef.current(err.message || 'Failed to add pages from images.', 'error');
    } finally {
      setAddingPages(false);
      setUploadProgress('');
      if (uploadInputRef.current) uploadInputRef.current.value = '';
    }
  };

  const handleCopyText = () => {
    navigator.clipboard.writeText(pageContent);
    setCopied(true);
    if (showToast) showToast('Page text copied to clipboard!', 'info');
    setTimeout(() => setCopied(false), 2000);
  };

  const handleDownloadPdf = async () => {
    setDownloadingPdf(true);
    try {
      if (showToast) showToast('Compiling full notebook PDF with ReportLab...', 'info');
      const filename = await api.downloadNotebookPdf(notebook.id, notebook.title);
      if (showToast) showToast(`Downloaded ${filename}!`, 'success');
    } catch (err) {
      console.error('Download notebook PDF error:', err);
      if (showToast) showToast(err.message || 'Failed to download notebook PDF.', 'error');
    } finally {
      setDownloadingPdf(false);
    }
  };

  const handleDownloadMd = async () => {
    setDownloadingMd(true);
    try {
      const filename = await api.downloadNotebookMd(notebook.id, notebook.title);
      if (showToast) showToast(`Downloaded ${filename}!`, 'success');
    } catch (err) {
      console.warn('Backend notebook MD export failed, falling back to local compilation:', err);
      try {
        let fullMd = `# ${notebook.title || 'Untitled Notebook'}\n\n`;
        if (notebook.description) fullMd += `> ${notebook.description}\n\n---\n\n`;
        if (notebook.pages && notebook.pages.length > 0) {
          notebook.pages.forEach((p, idx) => {
            fullMd += `## Page ${p.page_number || idx + 1}: ${p.title || 'Untitled Page'}\n\n${p.content || ''}\n\n---\n\n`;
          });
        }
        const blob = new Blob([fullMd], { type: 'text/markdown;charset=utf-8' });
        const cleanTitle = (notebook.title || 'notebook').toLowerCase().replace(/[^a-z0-9_-]/g, '_');
        const filename = `${cleanTitle}.md`;
        const blobUrl = window.URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.style.display = 'none';
        link.href = blobUrl;
        link.download = filename;
        document.body.appendChild(link);
        link.click();
        setTimeout(() => {
          try {
            document.body.removeChild(link);
            window.URL.revokeObjectURL(blobUrl);
          } catch (_) {}
        }, 10000);
        if (showToast) showToast(`Downloaded ${filename}!`, 'success');
      } catch (localErr) {
        if (showToast) showToast(err.message || 'Failed to download Markdown.', 'error');
      }
    } finally {
      setDownloadingMd(false);
    }
  };

  if (loading) {
    return (
      <div className="modal-backdrop" onClick={onClose}>
        <div className="modal-content" style={{ padding: '40px', textAlign: 'center', maxWidth: '400px' }} onClick={e => e.stopPropagation()}>
          <p style={{ color: 'var(--text-muted)' }}>Opening notebook reader...</p>
        </div>
      </div>
    );
  }

  if (!notebook) return null;

  // Compute Grid Columns dynamically
  const getGridTemplateColumns = () => {
    if (showChatDrawer && isChatExpanded) {
      return '1fr 1.6fr'; // Wide chat view alongside notes
    }
    if (showChatDrawer) {
      if (currentLayout === 'split') {
        return '1fr 0.9fr 400px';
      }
      return '1fr 400px';
    }
    return currentLayout === 'split' ? '1.1fr 0.9fr' : '1fr';
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div 
        className="modal-content"
        onClick={e => e.stopPropagation()}
        style={{
          maxWidth: showChatDrawer ? (isChatExpanded ? '1540px' : '1420px') : '1280px',
          width: '96vw',
          height: '92vh',
          maxHeight: '92vh',
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
          overscrollBehavior: 'contain',
          position: 'relative',
          transition: 'max-width 0.2s ease'
        }}
      >
        {/* Hidden File Input for Adding Photo Pages */}
        <input
          ref={uploadInputRef}
          type="file"
          multiple
          accept="image/*,.pdf"
          style={{ display: 'none' }}
          onChange={handleUploadNewPages}
        />

        {/* Top Header Bar */}
        <div style={{
          padding: '12px 24px',
          borderBottom: '1px solid var(--border-subtle)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          background: 'rgba(15, 23, 42, 0.95)',
          gap: '16px',
          flexWrap: 'wrap',
          flexShrink: 0
        }}>
          {/* Title & Subject */}
          <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
            <div style={{
              width: '36px',
              height: '36px',
              borderRadius: '10px',
              background: notebook.cover_color || '#6366f1',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: '#ffffff',
              flexShrink: 0
            }}>
              <BookOpen size={20} />
            </div>
            <div>
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                <h2 style={{ fontSize: '1.15rem', fontWeight: 800, color: 'var(--text-main)' }}>
                  {notebook.title}
                </h2>
                <span className="tag-badge" style={{ fontSize: '0.72rem' }}>
                  {notebook.subject_tag || 'Notebook'}
                </span>
              </div>
              <p style={{ fontSize: '0.75rem', color: 'var(--text-muted)' }}>
                Page {activePageIndex + 1} of {totalPages} &bull; Shortcuts: [1] Notes &bull; [2] Split &bull; [3] Photo
              </p>
            </div>
          </div>

          {/* 3-Way Layout Switcher (Notes Only | Split View | Photo Only) */}
          {hasImage && !isChatExpanded && (
            <div style={{
              display: 'flex',
              background: 'rgba(15, 23, 42, 0.8)',
              borderRadius: 'var(--radius-md)',
              border: '1px solid var(--border-subtle)',
              padding: '3px'
            }}>
              <button
                onClick={() => setViewLayout('notes')}
                title="Full-Width Notes Only (Key 1)"
                style={{
                  padding: '5px 12px',
                  borderRadius: '6px',
                  border: 'none',
                  cursor: 'pointer',
                  fontSize: '0.78rem',
                  fontWeight: 600,
                  display: 'flex',
                  alignItems: 'center',
                  gap: '5px',
                  background: currentLayout === 'notes' ? 'rgba(99, 102, 241, 0.35)' : 'transparent',
                  color: currentLayout === 'notes' ? '#ffffff' : 'var(--text-muted)',
                  transition: 'all 0.15s ease'
                }}
              >
                <FileText size={13} />
                <span>Notes Only</span>
              </button>

              <button
                onClick={() => setViewLayout('split')}
                title="Side-by-Side Split View (Key 2)"
                style={{
                  padding: '5px 12px',
                  borderRadius: '6px',
                  border: 'none',
                  cursor: 'pointer',
                  fontSize: '0.78rem',
                  fontWeight: 600,
                  display: 'flex',
                  alignItems: 'center',
                  gap: '5px',
                  background: currentLayout === 'split' ? 'rgba(99, 102, 241, 0.35)' : 'transparent',
                  color: currentLayout === 'split' ? '#ffffff' : 'var(--text-muted)',
                  transition: 'all 0.15s ease'
                }}
              >
                <Columns2 size={13} />
                <span>Split View</span>
              </button>

              <button
                onClick={() => setViewLayout('photo')}
                title="Full Photo View (Key 3)"
                style={{
                  padding: '5px 12px',
                  borderRadius: '6px',
                  border: 'none',
                  cursor: 'pointer',
                  fontSize: '0.78rem',
                  fontWeight: 600,
                  display: 'flex',
                  alignItems: 'center',
                  gap: '5px',
                  background: currentLayout === 'photo' ? 'rgba(99, 102, 241, 0.35)' : 'transparent',
                  color: currentLayout === 'photo' ? '#ffffff' : 'var(--text-muted)',
                  transition: 'all 0.15s ease'
                }}
              >
                <ImageIcon size={13} />
                <span>Photo Only</span>
              </button>
            </div>
          )}

          {/* Action Toolbar */}
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            {/* Grounded RAG Chat Toggle Button */}
            <button
              className="btn btn-primary btn-sm"
              onClick={() => {
                setShowChatDrawer(prev => !prev);
                if (showChatDrawer) setIsChatExpanded(false);
              }}
              title="Chat with Notebook via Grounded RAG"
              style={{
                background: showChatDrawer 
                  ? 'linear-gradient(135deg, #06b6d4 0%, #3b82f6 100%)' 
                  : 'linear-gradient(135deg, var(--accent-primary) 0%, #06b6d4 100%)',
                boxShadow: showChatDrawer ? '0 0 12px rgba(6, 182, 212, 0.4)' : 'none',
                gap: '6px'
              }}
            >
              <Bot size={15} />
              <span>{showChatDrawer ? 'Hide Chat' : '💬 Chat AI (RAG)'}</span>
            </button>

            <button
              className="btn btn-secondary btn-sm"
              onClick={() => uploadInputRef.current?.click()}
              disabled={addingPages}
              title="Upload handwritten photos or PDF to append new pages"
              style={{ borderColor: 'rgba(99, 102, 241, 0.4)' }}
            >
              {addingPages ? (
                <>
                  <Loader2 size={14} className="animate-spin" />
                  <span>{uploadProgress ? `Adding ${uploadProgress}...` : 'Transcribing...'}</span>
                </>
              ) : (
                <>
                  <UploadCloud size={14} color="#818cf8" />
                  <span>+ Add Pages</span>
                </>
              )}
            </button>

            <button
              className="btn btn-secondary btn-sm"
              onClick={handleCopyText}
              title="Copy current page text"
            >
              {copied ? <Check size={14} color="#34d399" /> : <Copy size={14} />}
              <span>{copied ? 'Copied' : 'Copy'}</span>
            </button>

            <button
              className="btn btn-secondary btn-sm"
              onClick={handleDownloadPdf}
              disabled={downloadingPdf}
              title="Download full notebook as PDF document"
              style={{ color: '#818cf8', gap: '5px' }}
            >
              {downloadingPdf ? <Loader2 size={14} className="animate-spin" /> : <Download size={14} />}
              <span>{downloadingPdf ? 'Exporting...' : 'PDF'}</span>
            </button>

            <button
              className="btn btn-secondary btn-sm"
              onClick={handleDownloadMd}
              disabled={downloadingMd}
              title="Download full notebook as Markdown"
              style={{ gap: '5px' }}
            >
              {downloadingMd ? <Loader2 size={14} className="animate-spin" /> : <FileText size={14} />}
              <span>{downloadingMd ? 'Exporting...' : '.MD'}</span>
            </button>

            <button
              className="btn btn-primary btn-sm"
              onClick={handleSavePage}
              disabled={savingPage}
            >
              <Save size={14} />
              <span>{savingPage ? 'Saving...' : 'Save'}</span>
            </button>

            <button className="btn btn-ghost btn-icon" onClick={onClose} title="Close Reader">
              <X size={20} />
            </button>
          </div>
        </div>

        {/* Grounded Citation Navigation Flash Banner */}
        {citationFlash && (
          <div style={{
            background: 'linear-gradient(90deg, rgba(99, 102, 241, 0.25) 0%, rgba(6, 182, 212, 0.25) 100%)',
            borderBottom: '1px solid rgba(99, 102, 241, 0.5)',
            padding: '7px 24px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: '10px',
            fontSize: '0.8rem',
            color: '#c7d2fe',
            fontWeight: 600
          }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
              <Sparkles size={14} color="#67e8f9" />
              <span>📍 Navigated from Grounded RAG Citation &bull; Active Source: Page {activePageIndex + 1}</span>
            </div>
            <button
              onClick={() => setCitationFlash(false)}
              style={{
                background: 'none',
                border: 'none',
                color: 'var(--text-dim)',
                cursor: 'pointer',
                padding: '2px'
              }}
              title="Dismiss citation indicator"
            >
              <X size={14} />
            </button>
          </div>
        )}

        {/* Semantic Cross-Notebook Links Banner (if related notebooks exist) */}
        {relatedNotebooks && relatedNotebooks.length > 0 && (
          <div style={{
            padding: '6px 20px',
            background: 'linear-gradient(90deg, rgba(99, 102, 241, 0.12) 0%, rgba(6, 182, 212, 0.08) 100%)',
            borderBottom: '1px solid rgba(99, 102, 241, 0.25)',
            display: 'flex',
            alignItems: 'center',
            gap: '10px',
            overflowX: 'auto',
            fontSize: '0.78rem',
            flexShrink: 0
          }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '5px', color: '#a5b4fc', fontWeight: 700, whiteSpace: 'nowrap' }}>
              <Link2 size={13} />
              <span>Related Notebooks:</span>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
              {relatedNotebooks.map((rel) => (
                <button
                  key={rel.id}
                  onClick={() => {
                    if (onSwitchNotebook) {
                      onSwitchNotebook(rel.id);
                    }
                  }}
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: '5px',
                    background: 'rgba(30, 41, 59, 0.75)',
                    border: '1px solid rgba(99, 102, 241, 0.35)',
                    borderRadius: '6px',
                    padding: '2px 8px',
                    color: '#e0e7ff',
                    cursor: 'pointer',
                    fontSize: '0.74rem',
                    fontWeight: 600,
                    whiteSpace: 'nowrap',
                    transition: 'all 0.15s ease'
                  }}
                  title={`Shared concepts: ${rel.common_words ? rel.common_words.join(', ') : ''}`}
                >
                  <BookOpen size={11} color={rel.cover_color || '#818cf8'} />
                  <span>{rel.title}</span>
                  {rel.common_words && rel.common_words.length > 0 && (
                    <span style={{ color: 'var(--text-dim)', fontSize: '0.68rem' }}>
                      ({rel.common_words.slice(0, 2).join(', ')})
                    </span>
                  )}
                </button>
              ))}
            </div>
          </div>
        )}

        {/* Main Body: Dynamic Grid Container with minHeight: 0 and minWidth: 0 */}
        <div style={{
          display: 'grid',
          gridTemplateColumns: getGridTemplateColumns(),
          flex: 1,
          minHeight: 0,
          minWidth: 0,
          overflow: 'hidden',
          background: 'var(--bg-surface)'
        }}>
          {/* Column 1: Plain-Text Notes Editor (Shown when not in photo-only mode) */}
          {(currentLayout !== 'photo' || isChatExpanded) && (
            <div style={{
              padding: '20px 24px',
              overflowY: 'auto',
              minHeight: 0,
              minWidth: 0,
              display: 'flex',
              flexDirection: 'column',
              gap: '14px',
              borderRight: (currentLayout === 'split' || showChatDrawer) ? '1px solid var(--border-subtle)' : 'none'
            }}>
              {/* Informative banner when photo is hidden */}
              {hasImage && currentLayout === 'notes' && !isChatExpanded && (
                <div style={{
                  padding: '8px 14px',
                  background: 'rgba(99, 102, 241, 0.08)',
                  borderRadius: 'var(--radius-sm)',
                  border: '1px solid rgba(99, 102, 241, 0.2)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  fontSize: '0.78rem',
                  color: 'var(--text-muted)'
                }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                    <Eye size={14} color="#818cf8" />
                    <span>Original photo is hidden (Full-Width Focus Mode)</span>
                  </div>
                  <button
                    onClick={() => setViewLayout('split')}
                    style={{ background: 'transparent', border: 'none', color: '#818cf8', cursor: 'pointer', fontWeight: 600, fontSize: '0.78rem' }}
                  >
                    Show Photo in Split View &rarr;
                  </button>
                </div>
              )}

              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '10px' }}>
                <input
                  type="text"
                  className="input"
                  value={pageTitle}
                  onChange={e => setPageTitle(e.target.value)}
                  placeholder="Page Title..."
                  style={{ fontSize: '1.15rem', fontWeight: 700, flex: 1 }}
                />

                <button
                  className="btn btn-secondary btn-sm"
                  onClick={() => setShowChatDrawer(true)}
                  title="Ask AI questions about this page"
                  style={{
                    background: 'rgba(99, 102, 241, 0.15)',
                    border: '1px solid rgba(99, 102, 241, 0.35)',
                    color: '#c7d2fe',
                    fontSize: '0.78rem',
                    gap: '5px'
                  }}
                >
                  <Bot size={14} color="#818cf8" />
                  <span>Ask AI</span>
                </button>

                <button
                  className="btn btn-danger btn-sm btn-icon"
                  onClick={handleDeletePage}
                  title="Delete this page"
                >
                  <Trash2 size={15} />
                </button>
              </div>

              <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
                <div style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  marginBottom: '8px'
                }}>
                  <label style={{ fontSize: '0.78rem', fontWeight: 600, color: 'var(--text-dim)' }}>
                    PAGE CONTENT:
                  </label>

                  {/* Mode Switcher */}
                  <div style={{
                    display: 'flex',
                    background: 'rgba(15, 23, 42, 0.8)',
                    borderRadius: '6px',
                    border: '1px solid var(--border-subtle)',
                    padding: '2px'
                  }}>
                    <button
                      onClick={() => setPageViewMode('edit')}
                      style={{
                        padding: '3px 10px',
                        borderRadius: '4px',
                        border: 'none',
                        cursor: 'pointer',
                        fontSize: '0.74rem',
                        fontWeight: 600,
                        display: 'flex',
                        alignItems: 'center',
                        gap: '4px',
                        background: pageViewMode === 'edit' ? 'rgba(99, 102, 241, 0.35)' : 'transparent',
                        color: pageViewMode === 'edit' ? '#ffffff' : 'var(--text-muted)'
                      }}
                    >
                      <Edit3 size={12} />
                      <span>Edit Raw</span>
                    </button>
                    <button
                      onClick={() => setPageViewMode('preview')}
                      style={{
                        padding: '3px 10px',
                        borderRadius: '4px',
                        border: 'none',
                        cursor: 'pointer',
                        fontSize: '0.74rem',
                        fontWeight: 600,
                        display: 'flex',
                        alignItems: 'center',
                        gap: '4px',
                        background: pageViewMode === 'preview' ? 'linear-gradient(135deg, rgba(6, 182, 212, 0.3) 0%, rgba(99, 102, 241, 0.3) 100%)' : 'transparent',
                        color: pageViewMode === 'preview' ? '#38bdf8' : 'var(--text-muted)'
                      }}
                    >
                      <Eye size={12} />
                      <span>Rendered Preview (Math & Diagrams)</span>
                    </button>
                  </div>
                </div>

                {pageViewMode === 'edit' ? (
                  <textarea
                    className="textarea"
                    value={pageContent}
                    onChange={e => setPageContent(e.target.value)}
                    placeholder="Write or edit notes for this page... Supports LaTeX ($math$) and Mermaid (```mermaid) diagrams"
                    style={{
                      flex: 1,
                      minHeight: '280px',
                      fontFamily: 'var(--font-sans)',
                      fontSize: '0.94rem',
                      lineHeight: '1.7',
                      padding: '16px'
                    }}
                  />
                ) : (
                  <div style={{
                    flex: 1,
                    minHeight: '280px',
                    padding: '16px',
                    background: 'rgba(15, 23, 42, 0.5)',
                    border: '1px solid var(--border-subtle)',
                    borderRadius: 'var(--radius-md)',
                    overflowY: 'auto'
                  }}>
                    <NoteContentRenderer 
                      content={pageContent} 
                      onJumpToPage={(targetIdx) => handleSelectPage(targetIdx)}
                    />
                  </div>
                )}
              </div>
            </div>
          )}

          {/* Column 2: Original Handwritten Photo (Shown in 'photo' and 'split' modes when chat isn't expanded) */}
          {hasImage && currentLayout !== 'notes' && !isChatExpanded && (
            <div style={{
              background: '#040711',
              padding: '16px',
              minHeight: 0,
              minWidth: 0,
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              justifyContent: 'center',
              overflow: 'hidden',
              gap: '10px',
              borderRight: showChatDrawer ? '1px solid var(--border-subtle)' : 'none'
            }}>
              <div style={{
                flex: 1,
                width: '100%',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                overflow: 'auto',
                borderRadius: '8px',
                background: '#000000'
              }}>
                <img 
                  src={api.getImageUrl(activePage.image_path)}
                  alt={`Original Page ${activePage.page_number}`}
                  style={{
                    maxWidth: '100%',
                    maxHeight: '100%',
                    objectFit: 'contain',
                    borderRadius: '6px'
                  }}
                />
              </div>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', width: '100%', fontSize: '0.75rem', color: 'var(--text-dim)' }}>
                <span>Untouched Original Photo &bull; Page {activePage.page_number}</span>
                {currentLayout === 'photo' && (
                  <button
                    onClick={() => setViewLayout('split')}
                    style={{ background: 'transparent', border: 'none', color: '#818cf8', cursor: 'pointer', fontSize: '0.75rem', fontWeight: 600 }}
                  >
                    Back to Split View
                  </button>
                )}
              </div>
            </div>
          )}

          {/* Column 3: Grounded RAG AI Chat Drawer with Independent Scroll */}
          {showChatDrawer && (
            <div style={{ minHeight: 0, minWidth: 0, height: '100%', display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
              <NotebookChatDrawer
                notebookId={notebook.id}
                notebookTitle={notebook.title}
                totalPages={totalPages}
                currentPage={activePageIndex + 1}
                currentPageTitle={pageTitle || `Page ${activePageIndex + 1}`}
                currentPageContent={pageContent}
                onJumpToPage={(targetIdx) => handleSelectPage(targetIdx)}
                onClose={() => {
                  setShowChatDrawer(false);
                  setIsChatExpanded(false);
                }}
                isExpanded={isChatExpanded}
                onToggleExpand={() => setIsChatExpanded(prev => !prev)}
                showToast={showToast}
              />
            </div>
          )}
        </div>

        {/* Bottom Filmstrip / Page Turner Navigation */}
        <div style={{
          padding: '10px 24px',
          borderTop: '1px solid var(--border-subtle)',
          background: 'rgba(15, 23, 42, 0.95)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: '16px',
          flexShrink: 0
        }}>
          {/* Previous Page Button */}
          <button
            className="btn btn-secondary btn-sm"
            disabled={activePageIndex === 0}
            onClick={() => handleSelectPage(activePageIndex - 1)}
          >
            <ChevronLeft size={16} />
            <span>Prev Page</span>
          </button>

          {/* Center Thumbnail Strip */}
          <div style={{
            display: 'flex',
            alignItems: 'center',
            gap: '8px',
            overflowX: 'auto',
            padding: '4px',
            maxWidth: '600px'
          }}>
            {notebook.pages?.map((p, idx) => (
              <button
                key={p.id}
                onClick={() => handleSelectPage(idx)}
                style={{
                  padding: '6px 14px',
                  borderRadius: 'var(--radius-sm)',
                  border: idx === activePageIndex ? '1px solid var(--accent-primary)' : '1px solid var(--border-subtle)',
                  background: idx === activePageIndex ? 'rgba(99, 102, 241, 0.3)' : 'rgba(30, 41, 59, 0.6)',
                  color: idx === activePageIndex ? '#ffffff' : 'var(--text-muted)',
                  cursor: 'pointer',
                  fontSize: '0.8rem',
                  fontWeight: 600,
                  whiteSpace: 'nowrap',
                  transition: 'all 0.15s ease'
                }}
              >
                Page {p.page_number}
              </button>
            ))}

            <button
              onClick={() => uploadInputRef.current?.click()}
              className="btn btn-ghost btn-sm"
              style={{ color: 'var(--accent-secondary)', whiteSpace: 'nowrap' }}
              title="Upload photos or PDF to append as new pages"
            >
              <UploadCloud size={14} />
              <span>+ Add Photos</span>
            </button>

            <button
              onClick={handleAddBlankPage}
              className="btn btn-ghost btn-sm"
              style={{ color: 'var(--text-muted)', whiteSpace: 'nowrap' }}
              title="Add a blank text page"
            >
              <Plus size={14} />
              <span>+ Blank</span>
            </button>
          </div>

          {/* Next Page Button */}
          <button
            className="btn btn-secondary btn-sm"
            disabled={activePageIndex >= totalPages - 1}
            onClick={() => handleSelectPage(activePageIndex + 1)}
          >
            <span>Next Page</span>
            <ChevronRight size={16} />
          </button>
        </div>
      </div>
    </div>
  );
}
