function fish_prompt --description 'Current folder and Git branch'
    set -l last_status $status
    set -l branch (command git symbolic-ref --quiet --short HEAD 2>/dev/null)
    if test $status -eq 1
        set -l commit (command git rev-parse --short HEAD 2>/dev/null)
        if test -n "$commit"
            set branch "detached:$commit"
        end
    end

    set_color --bold 88adf5
    printf '%s' (prompt_pwd --dir-length=2 --full-length-dirs=2)

    if test -n "$branch"
        set_color normal
        set_color c3a6ea
        printf '  git:%s' "$branch"
    end

    set_color normal
    if test $last_status -eq 0
        set_color 8fd2d8
    else
        set_color f38e97
    end
    printf '  ❯ '
    set_color normal
end
