_genwal_completions()
{
    local cur prev words cword
    COMPREPLY=()
    cur="${COMP_WORDS[COMP_CWORD]}"
    prev="${COMP_WORDS[COMP_CWORD-1]}"
    cword="$COMP_CWORD"
    words=("${COMP_WORDS[@]}")

    local cmd="${words[1]:-}"
    local subcmd="${words[2]:-}"

    # Level 1: top-level commands
    if [ "$cword" -eq 1 ]; then
        COMPREPLY=( $(compgen -W "run preview composition content ai theme config schedule providers history refresh unset restore auto-compose mcp seed palette doctor logs status uninstall --version" -- "$cur") )
        return 0
    fi

    # Level 2: subcommands
    if [ "$cword" -eq 2 ]; then
        case "$cmd" in
            theme)    COMPREPLY=( $(compgen -W "list use edit" -- "$cur") ) ;;
            config)   COMPREPLY=( $(compgen -W "edit get set" -- "$cur") ) ;;
            schedule) COMPREPLY=( $(compgen -W "set list show remove" -- "$cur") ) ;;
            history)  COMPREPLY=( $(compgen -W "list apply" -- "$cur") ) ;;
            providers) COMPREPLY=( $(compgen -W "list" -- "$cur") ) ;;
            palette)  COMPREPLY=( $(compgen -W "preview" -- "$cur") ) ;;
            composition) COMPREPLY=( $(compgen -W "show set reset options" -- "$cur") ) ;;
            ai)       COMPREPLY=( $(compgen -W "status configure provider model key enable disable" -- "$cur") ) ;;
        esac
        return 0
    fi

    # composition set <key> <value> / composition reset <field>
    if [ "$cmd" = "composition" ]; then
        local fields="preset position position.horizontal position.vertical position.offset_x position.offset_y typography typography.heading_size typography.item_size typography.secondary_size typography.family typography.weight typography.line_height typography.letter_spacing typography.alignment spacing spacing.margin_x spacing.margin_y spacing.item spacing.section max_width columns show_title max_items safe_area contrast design_version"
        if [ "$cword" -eq 3 ] && [ "$subcmd" = "set" ]; then
            COMPREPLY=( $(compgen -W "$fields" -- "$cur") )
        elif [ "$cword" -ge 3 ] && [ "$subcmd" = "reset" ]; then
            COMPREPLY=( $(compgen -W "$fields" -- "$cur") )
        elif [ "$cword" -eq 4 ] && [ "$subcmd" = "set" ]; then
            local opts
            opts=$(genwal config options "composition.${words[3]}" 2>/dev/null)
            [ -n "$opts" ] && COMPREPLY=( $(compgen -W "$opts" -- "$cur") )
        fi
        return 0
    fi

    # Level 3+: context-aware completions
    if [ "$cmd" = "config" ]; then

        # config get <key> / config set <key>: suggest config keys
        if [ "$cword" -eq 3 ] && { [ "$subcmd" = "get" ] || [ "$subcmd" = "set" ]; }; then
            local keys
            keys=$(genwal config keys 2>/dev/null)
            COMPREPLY=( $(compgen -W "$keys" -- "$cur") )
            return 0
        fi

        # config set <key> <value>: suggest valid values for the key
        if [ "$cword" -eq 4 ] && [ "$subcmd" = "set" ]; then
            local opts
            opts=$(genwal config options "${words[3]}" 2>/dev/null)
            if [ -n "$opts" ]; then
                COMPREPLY=( $(compgen -W "$opts" -- "$cur") )
            fi
            return 0
        fi

        # config get <key> — no more args after the key
        if [ "$cword" -ge 4 ] && [ "$subcmd" = "get" ]; then
            COMPREPLY=()
            return 0
        fi

        return 0
    fi

    # theme use <name> / theme edit <name>
    if [ "$cmd" = "theme" ] && [ "$cword" -eq 3 ]; then
        if [ "$subcmd" = "use" ] || [ "$subcmd" = "edit" ]; then
            COMPREPLY=( $(compgen -W "minimal stoic terminal" -- "$cur") )
            return 0
        fi
    fi

    return 0
}

complete -o nosort -F _genwal_completions genwal
