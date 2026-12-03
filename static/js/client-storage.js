(() => {
    'use strict';

    const GTN_BETA_STORAGE_EXACT_KEYS = new Set([
        'gtn_theme',
        'gtn_lang',
        'gtn_ui_style',
        'gtn_ui_style_v2_migrated',
        'gtn_hidden_features_enabled',
        'gtn_show_english_card_names',
        'gtn_show_hand_order',
        'gtn_show_card_images',
        'gtn_fast_reward_animation',
        'gtn_ui_shell',
        'gtn_landscape_mode',
        'gtn_lock_aspect_ratio',
        'gtn_story_hide_card_borders',
        'gtn_audio_enabled',
        'gtn_audio_master',
        'gtn_audio_music',
        'gtn_audio_menu_music',
        'gtn_audio_battle_music',
        'gtn_audio_ui',
        'gtn_audio_sfx',
        'gtn_audio_settings_v3',
        'gtn_audio_settings_v4',
        'gtn_skin_config',
        'gtn_server',
        'gtn_disabled_mods',
        'gtn_known_official_mods',
        'gtn_official_mod_default_v2',
        'gtn_official_mod_default_v3',
        'gtn_community_mods',
        'gtn_settings_mod_tab',
        'gtn_solo_decks',
        'gtn_seen_intro',
        'gtn_story_test_warning_ack_v1',
        'preferred_mode',
    ]);
    const GTN_BETA_STORAGE_PREFIXES = [
        'gtn_settings_mod_detail_',
        'gtn_cards_cache_',
        'gtn_opening_events_cache_',
        'gtn_keybindings_',
    ];
    function betaKey(raw) {
        if (raw === 'preferred_mode') return 'gtn_beta_preferred_mode';
        if (GTN_BETA_STORAGE_EXACT_KEYS.has(raw)) return `gtn_beta_${raw.slice(4)}`;
        for (const prefix of GTN_BETA_STORAGE_PREFIXES) {
            if (raw.startsWith(prefix)) return `gtn_beta_${raw.slice(4)}`;
        }
        return raw;
    }

    const GTN_COOKIE_FALLBACK_KEYS = new Set([
        'gtn_theme',
        'gtn_lang',
        'gtn_ui_style',
        'gtn_ui_style_v2_migrated',
        'gtn_hidden_features_enabled',
        'gtn_show_english_card_names',
        'gtn_show_hand_order',
        'gtn_show_card_images',
        'gtn_fast_reward_animation',
        'gtn_ui_shell',
        'gtn_landscape_mode',
        'gtn_lock_aspect_ratio',
        'gtn_story_hide_card_borders',
        'gtn_story_speed',
        'gtn_story_speed_2x',
        'gtn_audio_enabled',
        'gtn_audio_master',
        'gtn_audio_music',
        'gtn_audio_story_music',
        'gtn_audio_menu_music',
        'gtn_audio_battle_music',
        'gtn_audio_ui',
        'gtn_audio_sfx',
        'gtn_audio_settings_v3',
        'gtn_audio_settings_v4',
        'gtn_skin_config',
        'gtn_server',
        'gtn_settings_mod_tab',
        'gtn_seen_intro',
        'gtn_story_test_warning_ack_v1',
        'gtn_nickname',
        'preferred_mode',
        'gtn_active_route',
        'gtn_disabled_mods',
        'gtn_known_official_mods',
        'gtn_official_mod_default_v2',
        'gtn_official_mod_default_v3',
        'gtn_changelog_read_version_v1',
        'gtn_changelog_read_latest_date_v1',
        'gtn_changelog_boot_version_v1',
        'gtn_changelog_read_receipt_v1',
    ]);
    const PENDING_PREFIX = '__gtn_storage_pending__:';

    function supportsCookie(key) {
        const normalized = key === 'gtn_beta_preferred_mode' ? 'preferred_mode'
            : key.startsWith('gtn_beta_') ? `gtn_${key.slice(9)}` : key;
        return GTN_COOKIE_FALLBACK_KEYS.has(normalized)
            || normalized.startsWith('gtn_keybindings_');
    }

    function readCookie(key) {
        try {
            const prefix = `${encodeURIComponent(key)}=`;
            const match = document.cookie.split(';').find(part => part.trimStart().startsWith(prefix));
            return match ? decodeURIComponent(match.trimStart().slice(prefix.length)) : null;
        } catch (_) {
            return null;
        }
    }

    function writeCookie(key, value) {
        try {
            const encoded = value === null ? '' : encodeURIComponent(value);
            const secure = window.location.protocol === 'https:' ? '; Secure' : '';
            const name = encodeURIComponent(key);
            // Oversized preferences belong in Web Storage. Remove an old cookie
            // so it cannot override a value the browser won't fit in a cookie.
            const expires = value === null || name.length + encoded.length > 3800;
            document.cookie = `${name}=${expires ? '' : encoded}; Max-Age=${expires ? 0 : 31536000}; Path=/; SameSite=Lax${secure}`;
        } catch (_) {}
    }

    function openStorage(name) {
        try { return window[name]; } catch (_) { return null; }
    }

    function read(storage, key) {
        try { return storage?.getItem(key); } catch (_) { return undefined; }
    }

    function write(storage, key, value) {
        try {
            if (value === null) storage?.removeItem(key);
            else storage?.setItem(key, value);
        } catch (_) {}
    }

    function create({ beta = false } = {}) {
        const persistent = openStorage('localStorage');
        const session = openStorage('sessionStorage');
        const memory = new Map();
        const mapKey = beta ? key => betaKey(String(key)) : String;

        function durableValue(key) {
            const cookie = supportsCookie(key) ? readCookie(key) : null;
            return cookie ?? read(persistent, key);
        }

        function getItem(key) {
            const mapped = mapKey(key);
            if (memory.has(mapped)) return memory.get(mapped);
            const pending = read(session, PENDING_PREFIX + mapped);
            if (pending === '0') return null;
            if (pending?.startsWith('1')) return pending.slice(1);
            const durable = durableValue(mapped);
            // Old clients mirrored all writes into sessionStorage. Preserve the
            // newest legacy deck, but never revive an old account after logout.
            if (mapped === 'gtn_solo_decks' || mapped === 'gtn_beta_solo_decks') {
                return read(session, mapped) ?? durable ?? null;
            }
            return durable ?? (mapped === 'gtn_account_user' ? null : read(session, mapped)) ?? null;
        }

        function update(key, value) {
            const mapped = mapKey(key);
            const pendingKey = PENDING_PREFIX + mapped;
            write(persistent, mapped, value);
            if (supportsCookie(mapped)) writeCookie(mapped, value);
            if (read(session, mapped) != null) write(session, mapped, null);
            // Record failed updates and deletions per key. A stale durable copy
            // must not win over a newer tab-local update after a reload.
            const resolved = durableValue(mapped) === value && read(session, mapped) == null;
            const pending = resolved ? null : value === null ? '0' : `1${value}`;
            let stored = read(session, pendingKey);
            if ((stored ?? null) !== pending) {
                write(session, pendingKey, pending);
                stored = read(session, pendingKey);
            }
            if ((stored ?? null) === pending) {
                memory.delete(mapped);
            } else {
                memory.set(mapped, value);
            }
        }

        window.addEventListener('storage', event => {
            if (event.storageArea !== persistent || event.key === null) return;
            if (read(persistent, event.key) !== event.newValue) return;
            memory.delete(event.key);
            write(session, PENDING_PREFIX + event.key, null);
            write(session, event.key, null);
        });

        return Object.freeze({
            getItem,
            setItem(key, value) { update(key, String(value)); },
            removeItem(key) { update(key, null); },
            isPersistent(key) {
                const mapped = mapKey(key);
                const durable = durableValue(mapped);
                // An unset preference can still be saved on a browser that
                // provides usable storage.
                return durable !== undefined && getItem(key) === durable;
            },
            hasPersistentValue(key, value) {
                return read(persistent, mapKey(key)) === value && getItem(key) === value;
            },
        });
    }

    window.GTNClientStorage = Object.freeze({ create });
})();
